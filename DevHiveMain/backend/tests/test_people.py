"""Adding people by GitHub username, their roles, repository limits, and claiming invitations at sign-in."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from app.config import Settings
from app.main import create_app
from app.models import CommitRecord, GitHubInvite, Invitation, MemberRepoAccess, Membership
from helpers import give_github_token
from test_flow import FakeGitHub

SECRET = "testing-secret-at-least-32-characters-long"
VERIFIER = "v" * 64
OWNER_TOKEN = "owner-github-token-with-many-characters"
GRANTS = {
    "code-octocat": ("tok-octocat", {"read:user", "user:email"}),
    "code-octocat-repo": ("tok-octocat-repo", {"repo", "read:user", "user:email"}),
    "code-newbie": ("tok-newbie", {"read:user", "user:email"}),
    "code-existing": ("tok-existing", {"read:user", "user:email"}),
}
ACCOUNTS = {
    "tok-octocat": {"id": 5001, "login": "octocat", "name": "Octo Cat"},
    "tok-octocat-repo": {"id": 5001, "login": "octocat", "name": "Octo Cat"},
    "tok-newbie": {"id": 1001, "login": "newbie", "name": "New Person"},
    "tok-existing": {"id": 2002, "login": "existing-dev", "name": "Existing Dev"},
}
EMAILS = {token: [{"email": f"{data['login']}@example.com", "verified": True, "primary": True}]
          for token, data in ACCOUNTS.items()}
PUBLIC = {
    "octocat": {"id": 5001, "login": "octocat", "name": "Octo Cat", "type": "User", "avatar_url": "https://a/5001"},
    "newbie": {"id": 1001, "login": "newbie", "name": "New Person", "type": "User", "avatar_url": "https://a/1001"},
    "existing-dev": {"id": 2002, "login": "existing-dev", "name": "Existing Dev", "type": "User", "avatar_url": "https://a/2002"},
    "acme": {"id": 9, "login": "acme", "name": "Acme", "type": "Organization", "avatar_url": "https://a/9"},
}


def fake_exchange(client_id, client_secret, code, verifier, redirect_uri):
    token, scopes = GRANTS[code]
    return {"token": token, "scopes": set(scopes)}


class AuthGitHub(FakeGitHub):
    """For sign-in and token connection: who a token belongs to."""
    def identity(self):
        return dict(ACCOUNTS.get(self.token) or {"login": self.token})

    def emails(self):
        return EMAILS.get(self.token, [])


class PeopleGitHub:
    """GitHub's public profiles and a repository's collaborators."""
    calls = []

    def __init__(self, token):
        self.token = token

    def user(self, login):
        PeopleGitHub.calls.append(login)
        data = PUBLIC.get(login.lower())
        if data is None:
            raise HTTPException(404, "GitHub resource not found")
        return dict(data)

    def collaborators(self, owner, name):
        if name == "beta":
            raise HTTPException(502, "GitHub token denied or rate limit reached")
        return [{"login": "octocat", "avatar_url": "https://a/5001"}, {"login": "sam", "avatar_url": "https://a/sam"},
                {"login": "dana-dev", "avatar_url": "https://a/dana"}]


class PeopleBase(unittest.TestCase):
    def setUp(self):
        PeopleGitHub.calls = []
        self.tmp = tempfile.TemporaryDirectory()
        self.url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        self.app = create_app(Settings(self.url, SECRET, github_client_id="client-id", github_client_secret="client-secret",
                                       site_url="https://devhive.example"))
        self.client = TestClient(self.app)
        for item in (patch("app.routes.auth.exchange_code", fake_exchange), patch("app.routes.auth.GitHubClient", AuthGitHub),
                     patch("app.routes.repositories.GitHubClient", AuthGitHub), patch("app.routes.people.GitHubClient", PeopleGitHub)):
            item.start()
            self.addCleanup(item.stop)
        self.owner, self.owner_headers = self.register("owner@example.com", "Owner")
        self.project_id = self.client.post("/projects", headers=self.owner_headers, json={"name": "Demo"}).json()["id"]
        give_github_token(self.app, self.owner["id"], OWNER_TOKEN)
        self.alpha = self.link("alpha")
        self.beta = self.link("beta")
        roles = {r["name"]: r["id"] for r in self.client.get(f"/projects/{self.project_id}/roles", headers=self.owner_headers).json()}
        self.viewer, self.member_role, self.admin = roles["Viewer"], roles["Member"], roles["Admin"]

    def tearDown(self):
        self.client.close()
        self.app.state.engine.dispose()
        self.tmp.cleanup()

    def register(self, email, name):
        response = self.client.post("/auth/register", json={"email": email, "name": name, "password": "a-long-test-password"})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["user"], {"Authorization": "Bearer " + response.json()["token"]}

    def link(self, name):
        response = self.client.post(f"/projects/{self.project_id}/repositories", headers=self.owner_headers,
                                    json={"github_owner": "team", "github_name": name})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def github_signin(self, code):
        response = self.client.post("/auth/github/signin", json={
            "code": code, "code_verifier": VERIFIER, "redirect_uri": "http://127.0.0.1:3000/api/github/callback"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["user"], {"Authorization": "Bearer " + response.json()["token"]}

    def add(self, headers=None, expect=201, **body):
        response = self.client.post(f"/projects/{self.project_id}/people", headers=headers or self.owner_headers, json=body)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def people(self, headers=None):
        return self.client.get(f"/projects/{self.project_id}/people", headers=headers or self.owner_headers).json()

    def member_with(self, email, name, role, **extra):
        user, headers = self.register(email, name)
        self.add(email=email, role_id=role, **extra)
        return user, headers

    def repos_of(self, headers):
        return [r["id"] for r in self.client.get(f"/projects/{self.project_id}/repositories", headers=headers).json()]


class RolesTest(PeopleBase):
    def test_a_new_workspace_starts_with_viewer_member_and_admin(self):
        roles = {r["name"]: r for r in self.client.get(f"/projects/{self.project_id}/roles", headers=self.owner_headers).json()}
        self.assertEqual(set(roles), {"Viewer", "Member", "Admin"})
        self.assertIn("manage_members", roles["Admin"]["permissions"])
        self.assertNotIn("manage_members", roles["Member"]["permissions"])
        catalog = {item["name"] for item in self.client.get("/permissions", headers=self.owner_headers).json()}
        self.assertIn("manage_members", catalog)

    def test_the_permission_shows_in_the_project_for_admins_only(self):
        _, admin = self.member_with("admin@example.com", "Admin Person", self.admin)
        _, member = self.member_with("member@example.com", "Member Person", self.member_role)
        self.assertIn("manage_members", self.client.get(f"/projects/{self.project_id}", headers=admin).json()["permissions"])
        self.assertNotIn("manage_members", self.client.get(f"/projects/{self.project_id}", headers=member).json()["permissions"])


class AddByGitHubTest(PeopleBase):
    def test_lookup_accepts_a_name_an_at_sign_or_a_profile_link(self):
        for typed in ("octocat", "@octocat", "https://github.com/octocat/", "https://github.com/octocat?tab=repos"):
            found = self.client.get(f"/projects/{self.project_id}/people/lookup", headers=self.owner_headers, params={"login": typed}).json()
            self.assertEqual((found["login"], found["id"], found["has_account"], found["is_member"]), ("octocat", "5001", False, False), typed)
        self.assertEqual(PeopleGitHub.calls, ["octocat"] * 4)

    def test_bad_names_organisations_and_unknown_accounts_are_rejected(self):
        look = lambda login: self.client.get(f"/projects/{self.project_id}/people/lookup", headers=self.owner_headers, params={"login": login})  # noqa: E731
        self.assertEqual(look("not a name!").status_code, 422)
        self.assertEqual(look("-bad").status_code, 422)
        self.assertEqual(look("acme").status_code, 422)
        self.assertEqual(look("nobody-here").status_code, 404)
        self.assertEqual(self.add(expect=422, github_login="acme", role_id=self.member_role)["detail"], "acme is an organisation, not a person")

    def test_someone_without_an_account_is_held_a_place_by_their_github_id(self):
        result = self.add(github_login="@octocat", role_id=self.member_role)
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["invite_url"], "https://devhive.example/login")
        self.assertEqual((result["invite"]["github_login"], result["invite"]["role_name"]), ("octocat", "Member"))
        with self.app.state.session_factory() as db:
            self.assertEqual(db.execute(select(GitHubInvite.github_id)).scalar_one(), "5001")
        listing = self.people()
        self.assertEqual([p["github_login"] for p in listing["pending"]], ["octocat"])
        self.assertEqual(len(listing["people"]), 1)

    def test_inviting_again_updates_the_same_place(self):
        self.add(github_login="octocat", role_id=self.member_role)
        self.add(github_login="OctoCat", role_id=self.viewer)
        pending = self.people()["pending"]
        self.assertEqual([(p["github_login"], p["role_name"]) for p in pending], [("octocat", "Viewer")])

    def test_the_invited_account_joins_when_it_signs_in_with_github(self):
        self.add(github_login="octocat", role_id=self.member_role)
        user, headers = self.github_signin("code-octocat")
        self.assertEqual([p["id"] for p in self.client.get("/projects", headers=headers).json()], [self.project_id])
        listing = self.people()
        self.assertEqual(listing["pending"], [])
        joined = next(p for p in listing["people"] if p["user_id"] == user["id"])
        self.assertEqual((joined["github_login"], joined["role_name"], joined["repository_ids"]), ("octocat", "Member", None))
        self.assertEqual(set(self.repos_of(headers)), {self.alpha, self.beta})

    def test_a_different_github_account_cannot_claim_it(self):
        self.add(github_login="octocat", role_id=self.admin)
        _, stranger = self.github_signin("code-newbie")
        self.assertEqual(self.client.get("/projects", headers=stranger).json(), [])
        with self.app.state.session_factory() as db:
            self.assertEqual(len(db.execute(select(GitHubInvite)).scalars().all()), 1)  # still waiting for the right account

    def test_an_existing_account_joins_at_once(self):
        user, _ = self.github_signin("code-existing")
        result = self.add(github_login="existing-dev", role_id=self.member_role)
        self.assertEqual((result["status"], result["person"]["user_id"], result["person"]["role_name"]), ("member", user["id"], "Member"))
        self.assertEqual(self.people()["pending"], [])

    def test_a_place_waiting_for_an_account_that_then_joins_is_cleared(self):
        self.add(github_login="existing-dev", role_id=self.viewer)
        self.assertEqual(len(self.people()["pending"]), 1)
        self.github_signin("code-existing")  # claims the waiting place
        self.assertEqual(self.people()["pending"], [])
        again = self.add(github_login="existing-dev", role_id=self.admin)
        self.assertEqual((again["status"], again["person"]["role_name"]), ("member", "Admin"))

    def test_connecting_github_claims_a_github_invite_but_never_an_email_invite(self):
        self.add(email="someone-else@example.com", role_id=self.admin)  # waits for an address nobody has verified
        self.add(github_login="octocat", role_id=self.viewer)
        joiner, joiner_headers = self.register("joiner@example.com", "Joiner")
        # an invitation for the joiner's own (unverified) address must not be claimed by merely connecting GitHub
        self.add(email="joiner-later@example.com", role_id=self.admin)
        with self.app.state.session_factory() as db:
            db.add(Invitation(project_id=self.project_id, email="joiner@example.com", role_id=self.admin, invited_by=self.owner["id"]))
            db.commit()
        response = self.client.post("/auth/github/connect", headers=joiner_headers, json={
            "code": "code-octocat-repo", "code_verifier": VERIFIER, "redirect_uri": "http://127.0.0.1:3000/api/github/callback"})
        self.assertEqual(response.status_code, 200, response.text)
        person = next(p for p in self.people()["people"] if p["user_id"] == joiner["id"])
        self.assertEqual(person["role_name"], "Viewer")
        self.assertEqual({p["email"] for p in self.people()["pending"] if p["kind"] == "email"},
                         {"someone-else@example.com", "joiner-later@example.com", "joiner@example.com"})

    def test_suggestions_offer_collaborators_and_committers_who_are_not_in_yet(self):
        with self.app.state.session_factory() as db:
            db.add(CommitRecord(repository_id=self.alpha, branch="main", sha="a" * 40, author="Dana (@dana-dev)",
                                committed_at="2026-01-01T00:00:00Z", message="m", files_json="[]", diff_summary=""))
            db.add(CommitRecord(repository_id=self.alpha, branch="main", sha="b" * 40, author="Erin (@erin-codes)",
                                committed_at="2026-01-02T00:00:00Z", message="m", files_json="[]", diff_summary=""))
            db.commit()
        self.add(github_login="octocat", role_id=self.member_role)  # already waiting: not suggested again
        found = {s["login"]: s["source"] for s in self.client.get(
            f"/projects/{self.project_id}/people/suggestions", headers=self.owner_headers).json()["suggestions"]}
        self.assertEqual(found, {"sam": "collaborator", "dana-dev": "collaborator", "erin-codes": "committer"})


class GuardTest(PeopleBase):
    def test_only_people_with_the_permission_can_manage_people(self):
        _, member = self.member_with("member@example.com", "Member Person", self.member_role)
        _, viewer = self.member_with("viewer@example.com", "Viewer Person", self.viewer)
        for headers in (member, viewer):
            self.add(headers=headers, expect=403, github_login="octocat", role_id=self.viewer)
            self.assertEqual(self.client.get(f"/projects/{self.project_id}/people/lookup", headers=headers,
                                             params={"login": "octocat"}).status_code, 403)
        listing = self.people(member)
        self.assertFalse(listing["can_manage"])
        self.assertEqual(listing["pending"], [])  # waiting invitations are for managers only
        self.assertEqual(len(listing["people"]), 3)

    def test_an_admin_can_manage_members_but_never_the_owner(self):
        _, admin = self.member_with("admin@example.com", "Admin Person", self.admin)
        self.assertTrue(self.people(admin)["can_manage"])
        added = self.add(headers=admin, github_login="octocat", role_id=self.member_role)
        self.assertEqual(added["status"], "pending")
        self.assertEqual(self.client.put(f"/projects/{self.project_id}/people/{self.owner['id']}", headers=admin,
                                         json={"role_id": self.viewer}).status_code, 409)
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/people/{self.owner['id']}", headers=admin).status_code, 409)
        self.add(headers=admin, expect=409, email="owner@example.com", role_id=self.viewer)

    def test_nobody_can_give_a_role_with_permissions_they_lack(self):
        manager = self.client.post(f"/projects/{self.project_id}/roles", headers=self.owner_headers,
                                   json={"name": "Lead", "permissions": ["manage_members", "push"]}).json()["id"]
        pusher = self.client.post(f"/projects/{self.project_id}/roles", headers=self.owner_headers,
                                  json={"name": "Pusher", "permissions": ["push"]}).json()["id"]
        _, lead = self.member_with("lead@example.com", "Lead Person", manager)
        self.add(headers=lead, expect=403, github_login="octocat", role_id=self.admin)
        self.add(headers=lead, expect=403, github_login="octocat", role_id=self.member_role)  # Member also writes TCC
        self.assertEqual(self.add(headers=lead, github_login="octocat", role_id=pusher)["status"], "pending")
        # ...and cannot cancel or change a grant above their own
        other, _ = self.member_with("boss@example.com", "Boss", self.admin)
        self.assertEqual(self.client.put(f"/projects/{self.project_id}/people/{other['id']}", headers=lead,
                                         json={"role_id": pusher}).status_code, 403)
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/people/{other['id']}", headers=lead).status_code, 403)
        waiting = self.add(github_login="newbie", role_id=self.admin)["invite"]["id"]
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/invites/{waiting}", headers=lead).status_code, 403)

    def test_adding_someone_by_email_follows_the_manage_members_permission(self):
        """Ported from the removed /members and /invitations routes: a Member may not add or see waiting invitations, an Admin may."""
        _, member = self.member_with("member@example.com", "Member Person", self.member_role)
        _, admin = self.member_with("admin@example.com", "Admin Person", self.admin)
        self.add(headers=member, expect=403, email="member@example.com", role_id=self.viewer)
        changed = self.add(headers=admin, email="member@example.com", role_id=self.viewer)  # an existing account joins (or changes) at once
        self.assertEqual((changed["status"], changed["person"]["role_name"]), ("member", "Viewer"))
        self.add(headers=admin, email="later@example.com", role_id=self.viewer)
        self.assertEqual(self.people(member)["pending"], [])
        self.assertEqual([p["email"] for p in self.people(admin)["pending"]], ["later@example.com"])

    def test_exactly_one_of_username_and_email_is_required(self):
        self.add(expect=422, role_id=self.member_role)
        self.add(expect=422, role_id=self.member_role, github_login="octocat", email="a@example.com")
        self.add(expect=404, github_login="octocat", role_id="no-such-role")

    def test_outsiders_see_nothing(self):
        _, outsider = self.register("outsider@example.com", "Outsider")
        self.assertEqual(self.client.get(f"/projects/{self.project_id}/people", headers=outsider).status_code, 404)
        self.add(headers=outsider, expect=404, github_login="octocat", role_id=self.viewer)


class EmailAndInviteTest(PeopleBase):
    def test_an_email_without_an_account_waits_and_reports_that_nothing_was_sent(self):
        result = self.add(email="Later@Example.com", role_id=self.member_role)
        self.assertEqual((result["status"], result["emailed"], result["invite"]["email"]), ("pending", False, "later@example.com"))
        with patch("app.routes.people.send_invitation") as send:
            again = self.add(email="later@example.com", role_id=self.viewer)
        send.assert_called_once()
        self.assertTrue(again["emailed"])
        self.assertEqual([(p["email"], p["role_name"]) for p in self.people()["pending"]], [("later@example.com", "Viewer")])

    def test_an_email_with_an_account_joins_at_once(self):
        user, _ = self.register("known@example.com", "Known")
        result = self.add(email="known@example.com", role_id=self.member_role)
        self.assertEqual((result["status"], result["person"]["user_id"]), ("member", user["id"]))

    def test_either_kind_of_waiting_invitation_can_be_cancelled(self):
        github = self.add(github_login="octocat", role_id=self.viewer)["invite"]["id"]
        email = self.add(email="later@example.com", role_id=self.viewer)["invite"]["id"]
        for invite in (github, email):
            self.assertEqual(self.client.delete(f"/projects/{self.project_id}/invites/{invite}", headers=self.owner_headers).status_code, 204)
        self.assertEqual(self.people()["pending"], [])
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/invites/{github}", headers=self.owner_headers).status_code, 404)

    def test_an_email_invitation_keeps_its_repository_limit_until_claimed(self):
        self.add(email="later@example.com", role_id=self.member_role, repository_ids=[self.alpha])
        with self.app.state.session_factory() as db:
            self.assertEqual(db.execute(select(Invitation.repository_ids_json)).scalar_one(), f'["{self.alpha}"]')
        self.assertEqual(self.people()["pending"][0]["repository_ids"], [self.alpha])


class RepositoryLimitTest(PeopleBase):
    def test_a_limited_person_sees_only_their_repositories(self):
        _, member = self.member_with("member@example.com", "Member Person", self.member_role, repository_ids=[self.alpha])
        self.assertEqual(self.repos_of(member), [self.alpha])
        self.assertEqual(self.client.get(f"/repositories/{self.alpha}", headers=member).status_code, 200)
        self.assertEqual(self.client.get(f"/repositories/{self.beta}", headers=member).status_code, 404)
        self.assertEqual(self.client.get(f"/repositories/{self.beta}/branches", headers=member).status_code, 404)
        self.assertEqual(self.client.post(f"/repositories/{self.beta}/chat", headers=member,
                                          json={"branch": "main", "message": "hello there"}).status_code, 404)
        self.assertEqual(set(self.repos_of(self.owner_headers)), {self.alpha, self.beta})

    def test_a_limit_can_be_changed_and_lifted(self):
        user, member = self.member_with("member@example.com", "Member Person", self.member_role, repository_ids=[self.alpha])
        url = f"/projects/{self.project_id}/people/{user['id']}"
        changed = self.client.put(url, headers=self.owner_headers, json={"repository_ids": [self.beta]}).json()
        self.assertEqual(changed["repository_ids"], [self.beta])
        self.assertEqual(self.repos_of(member), [self.beta])
        lifted = self.client.put(url, headers=self.owner_headers, json={"all_repositories": True}).json()
        self.assertIsNone(lifted["repository_ids"])
        self.assertEqual(set(self.repos_of(member)), {self.alpha, self.beta})
        with self.app.state.session_factory() as db:
            self.assertEqual(db.execute(select(MemberRepoAccess)).scalars().all(), [])

    def test_a_limit_must_name_repositories_of_this_workspace(self):
        _, other = self.register("other-owner@example.com", "Other Owner")
        foreign = self.client.post("/projects", headers=other, json={"name": "Elsewhere"}).json()["id"]
        self.assertTrue(foreign)
        self.add(expect=422, github_login="octocat", role_id=self.member_role, repository_ids=["not-a-repository"])
        self.add(expect=422, github_login="octocat", role_id=self.member_role, repository_ids=[])

    def test_a_limit_fails_closed_if_the_allowed_repositories_disappear(self):
        _, member = self.member_with("member@example.com", "Member Person", self.member_role, repository_ids=[self.alpha])
        with self.app.state.session_factory() as db:  # what deleting the repository does to its access rows
            db.execute(delete(MemberRepoAccess))
            db.commit()
        self.assertEqual(self.repos_of(member), [])
        self.assertEqual(self.client.get(f"/repositories/{self.alpha}", headers=member).status_code, 404)

    def test_the_limit_travels_with_the_invitation(self):
        self.add(github_login="octocat", role_id=self.member_role, repository_ids=[self.alpha])
        _, headers = self.github_signin("code-octocat")
        self.assertEqual(self.repos_of(headers), [self.alpha])
        with self.app.state.session_factory() as db:
            self.assertTrue(db.execute(select(Membership.repo_limited)).scalars().all()[-1])

    def test_an_invitation_whose_repositories_have_gone_grants_none_rather_than_all(self):
        self.add(github_login="octocat", role_id=self.member_role, repository_ids=[self.alpha])
        with self.app.state.session_factory() as db:  # the repository was deleted before they signed in
            db.execute(GitHubInvite.__table__.update().values(repository_ids_json='["deleted-repository"]'))
            db.commit()
        _, headers = self.github_signin("code-octocat")
        self.assertEqual(self.repos_of(headers), [])
        self.assertEqual(self.client.get(f"/repositories/{self.alpha}", headers=headers).status_code, 404)

    def test_a_limited_person_cannot_add_repositories(self):
        _, admin = self.member_with("admin@example.com", "Admin Person", self.admin, repository_ids=[self.alpha])
        response = self.client.post(f"/projects/{self.project_id}/repositories", headers=admin,
                                    json={"github_owner": "team", "github_name": "gamma"})
        self.assertEqual(response.status_code, 403)
        self.assertIn("limited", response.json()["detail"])

    def test_an_admin_limited_to_one_repository_still_sees_the_others_in_the_people_list_only_as_ids(self):
        _, admin = self.member_with("admin@example.com", "Admin Person", self.admin, repository_ids=[self.alpha])
        self.assertEqual(self.people(admin)["your_repository_ids"], [self.alpha])
        self.assertIsNone(self.people()["your_repository_ids"])


class LeaveAndRemoveTest(PeopleBase):
    def test_anyone_can_leave_but_only_managers_remove_others(self):
        user, member = self.member_with("member@example.com", "Member Person", self.member_role)
        _, viewer = self.member_with("viewer@example.com", "Viewer Person", self.viewer)
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/people/{user['id']}", headers=viewer).status_code, 403)
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/people/{user['id']}", headers=member).status_code, 204)
        self.assertEqual(self.client.get("/projects", headers=member).json(), [])
        self.assertEqual(len(self.people()["people"]), 2)

    def test_the_owner_cannot_leave_and_a_removed_person_loses_their_repository_limit(self):
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/people/{self.owner['id']}", headers=self.owner_headers).status_code, 409)
        user, _ = self.member_with("member@example.com", "Member Person", self.member_role, repository_ids=[self.alpha])
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/people/{user['id']}", headers=self.owner_headers).status_code, 204)
        with self.app.state.session_factory() as db:
            self.assertEqual(db.execute(select(MemberRepoAccess)).scalars().all(), [])
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/people/{user['id']}", headers=self.owner_headers).status_code, 404)


if __name__ == "__main__":
    unittest.main()
