"""The explain-run routes, over HTTP: who may do what, how a refusal looks, what a poll returns. The engine and the worker
have their own tests (test_explain_runs.py); this file reuses its fakes (a scripted model, a fake clock, a synced
repository) and drives the worker with `run_pending`, so no test makes a real model call or really waits."""

import json
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app import usage
from app.config import Settings
from app.main import create_app
from app.models import ExplainRun, LLMUsage, Membership, Role, WorkspaceSettings
from app.permissions import Permission
from test_explain_runs import ExplainBase, ExplainGitHub, HEAD_B, SECRET

QUESTION = "How does calibrate_flux_capacitor work?"
LEAK = "AKIAABCDEFGHIJKLMNOP"


class ApiBase(ExplainBase):
    def runs_url(self, *parts):
        return "/".join([f"/repositories/{self.repo_id}/explain-runs", *parts])

    def member(self, email="member@example.com", name="Member"):
        """A workspace member with the Viewer role: (user, auth headers)."""
        person, headers = self.register(email, name)
        with self.factory() as db:
            role = db.execute(select(Role).where(Role.project_id == self.project_id, Role.name == "Viewer")).scalar_one()
            db.add(Membership(project_id=self.project_id, user_id=person["id"], role_id=role.id))
            db.commit()
        return person, headers

    def call(self, method, url, expect, headers=None, **kwargs):
        reply = self.client.request(method, url, headers=headers or self.owner_headers, **kwargs)
        self.assertEqual(reply.status_code, expect, reply.text)
        return reply

    def start(self, expect=202, headers=None, **body):
        """POST a run: a question run when `question` is given, else a walkthrough of the whole branch."""
        return self.call("POST", self.runs_url(), expect, headers, json={"branch": "main", **body})

    def run_id(self, reply):
        return reply.json()["run"]["id"]

    def fetch(self, run_id, expect=200, headers=None, **params):
        return self.call("GET", self.runs_url(run_id), expect, headers, params=params).json()

    def set_policy(self, answers):
        with self.factory() as db:
            db.merge(WorkspaceSettings(project_id=self.project_id, remote_answers=answers, remote_summaries=True))
            db.commit()

    def run_count(self):
        return self.scalar(select(func.count()).select_from(ExplainRun))


class ShapeTest(ApiBase):
    def test_a_walkthrough_and_a_question_start_with_202_and_the_run_view(self):
        walkthrough = self.start()
        view = walkthrough.json()["run"]
        self.assertEqual((view["mode"], view["status"], view["mine"], view["can_manage"]), ("walkthrough", "queued", True, True))
        self.assertEqual((walkthrough.json()["outcome"], walkthrough.json()["reused"], walkthrough.json()["joined"]), ("created", False, False))
        self.assertEqual(len(view["files"]), 8)
        self.assertTrue(all("text" not in row for row in view["files"]))  # a new run has no notes to send yet
        question = self.start(question=QUESTION, max_files=4).json()["run"]
        self.assertEqual((question["mode"], question["question"], question["max_files"]), ("question", QUESTION, 4))
        self.assertLessEqual(len(question["files"]), 4)
        self.assertEqual(self.model.of("files"), [])  # starting a run sends no file step; the worker does that later

    def test_the_estimate_has_the_shape_the_page_reads_and_makes_no_model_call(self):
        estimate = self.call("POST", self.runs_url("estimate"), 200, json={"branch": "main"}).json()
        self.assertEqual(set(estimate), {"mode", "files", "readable", "reused", "skipped", "file_steps", "reduce_steps", "steps",
                                         "calls", "tokens", "minutes", "routes", "quota_left", "cap_left", "limited", "of",
                                         "blocked"})
        self.assertEqual((estimate["mode"], estimate["files"], estimate["blocked"]), ("walkthrough", 8, None))
        asked = self.call("POST", self.runs_url("estimate"), 200, json={"branch": "main", "question": QUESTION}).json()
        self.assertEqual(asked["mode"], "question")
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.run_count(), 0)  # an estimate never leaves a run behind

    def test_the_branch_defaults_to_the_repositorys_and_a_scope_narrows_the_run(self):
        reply = self.call("POST", self.runs_url(), 202, json={"scope": ["core/"]})
        view = reply.json()["run"]
        self.assertEqual((view["branch"], view["scope"]), ("main", ["core"]))
        self.assertTrue(all(row["path"].startswith("core/") for row in view["files"]))

    def test_a_finished_run_is_polled_to_its_answer_and_listed(self):
        run_id = self.run_id(self.start())
        self.work()
        view = self.fetch(run_id)
        self.assertEqual((view["status"], view["answer_status"]), ("done", "ok"))
        self.assertIn("Here is the answer", view["answer"])
        self.assertEqual(view["result"]["explain"]["run_id"], run_id)
        listed = self.call("GET", self.runs_url(), 200, params={"branch": "main"}).json()["runs"]
        self.assertEqual([row["id"] for row in listed], [run_id])
        self.assertEqual((listed[0]["status"], listed[0]["mine"], listed[0]["can_manage"]), ("done", True, True))
        self.assertNotIn("files", listed[0])  # a summary, not the run

    def test_a_finished_question_run_shows_in_recent_questions_with_its_run_id(self):
        run_id = self.run_id(self.start(question=QUESTION))
        self.work()
        rows = self.call("GET", f"/repositories/{self.repo_id}/questions", 200, params={"branch": "main"}).json()["questions"]
        self.assertEqual([(row["run_id"], row["depth"], row["question"]) for row in rows], [(run_id, "very_high", QUESTION)])

    def test_the_list_can_be_narrowed_to_one_mode_and_needs_a_branch(self):
        walkthrough = self.run_id(self.start())
        question = self.run_id(self.start(question=QUESTION))
        both = self.call("GET", self.runs_url(), 200, params={"branch": "main"}).json()["runs"]
        self.assertEqual({row["id"] for row in both}, {walkthrough, question})
        only = self.call("GET", self.runs_url(), 200, params={"branch": "main", "mode": "question"}).json()["runs"]
        self.assertEqual([row["id"] for row in only], [question])
        self.call("GET", self.runs_url(), 422, params={"mode": "question"})  # no branch
        self.call("GET", self.runs_url(), 422, params={"branch": "main", "mode": "other"})
        self.call("GET", self.runs_url(), 422, params={"branch": "main", "limit": 0})
        self.call("GET", self.runs_url(), 422, params={"branch": "a..b"})

    def test_old_job_routes_are_gone(self):
        self.call("POST", f"/repositories/{self.repo_id}/chat/jobs", 404, json={"branch": "main", "message": "What does it do?"})
        self.call("GET", f"/repositories/{self.repo_id}/chat/jobs/anything", 404)


class ControlTest(ApiBase):
    def test_cancel_resume_and_delete_change_the_run_and_each_commits(self):
        run_id = self.run_id(self.start())
        cancelled = self.call("POST", self.runs_url(run_id, "cancel"), 200).json()
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(self.fetch(run_id)["status"], "cancelled")  # saved, not just returned
        refused = self.call("POST", self.runs_url(run_id, "resume"), 409)
        self.assertEqual(refused.json(), {"detail": "This run cannot be resumed.", "reason": "not_resumable"})
        self.call("DELETE", self.runs_url(run_id), 204)
        self.fetch(run_id, expect=404)
        self.assertEqual(self.run_count(), 0)

    def test_a_paused_run_is_resumed_and_finishes(self):
        run_id = self.run_id(self.start())
        self.work(max_steps=1)
        self.set_policy(False)
        self.work()
        paused = self.fetch(run_id)
        self.assertEqual((paused["status"], paused["status_reason"]), ("paused", "workspace_off"))
        self.call("POST", self.runs_url(run_id, "resume"), 200)  # a resume with no body; the worker checks the policy again
        self.work()
        self.assertEqual(self.fetch(run_id)["status_reason"], "workspace_off")  # still off: paused again, nothing sent
        self.set_policy(True)
        resumed = self.call("POST", self.runs_url(run_id, "resume"), 200, json={}).json()
        self.assertEqual(resumed["status"], "running")
        self.work()
        self.assertEqual(self.fetch(run_id)["status"], "done")

    def test_a_new_commit_asks_for_a_restart_on_it_and_a_restart_plans_again(self):
        run_id = self.run_id(self.start())
        self.work(max_steps=1)
        ExplainGitHub.HEAD = HEAD_B
        self.sync()
        self.work()
        self.assertEqual((self.fetch(run_id)["status"], self.fetch(run_id)["status_reason"]), ("paused", "index_changed"))
        refused = self.call("POST", self.runs_url(run_id, "resume"), 409)
        self.assertEqual(refused.json()["reason"], "index_changed")
        again = self.call("POST", self.runs_url(run_id, "resume"), 200, json={"replan": True}).json()
        self.assertEqual(again["status"], "planning")
        self.work()
        done = self.fetch(run_id)
        self.assertEqual((done["status"], done["head_sha"]), ("done", HEAD_B))


class PolicyApiTest(ApiBase):
    """Matrix 10 over HTTP: the workspace's AI policy and the daily budget."""
    settings_extra = {"workspace_daily_tokens": 20000}

    def test_outside_ai_off_and_no_local_model_is_a_409_and_nothing_is_sent(self):
        self.set_policy(False)
        estimate = self.call("POST", self.runs_url("estimate"), 200, json={"branch": "main"}).json()
        self.assertEqual(estimate["blocked"]["reason"], "workspace_off")
        refused = self.start(expect=409)
        self.assertEqual(refused.json()["reason"], "workspace_off")
        self.assertIsInstance(refused.json()["detail"], str)  # a flat body: the page reads `detail` like any other error
        self.assertIn("outside AI", refused.json()["detail"])
        self.start(expect=409, question=QUESTION)
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.run_count(), 0)

    def test_switching_outside_ai_off_mid_run_pauses_it_before_the_next_call(self):
        run_id = self.run_id(self.start())
        self.work(max_steps=1)
        sent = len(self.model.calls)
        self.set_policy(False)
        self.work(max_steps=5)  # a worker that ignored the policy would go on calling: the step limit makes that a failure, not a hang
        view = self.fetch(run_id)
        self.assertEqual((view["status"], view["status_reason"]), ("paused", "workspace_off"))
        self.assertIn("switched off", view["wait_reason"])
        self.assertEqual(len(self.model.calls), sent)  # nothing more was sent
        self.assertEqual(view["progress"]["phase"], "reading")

    def spend_the_day(self, tokens):
        with self.factory() as db:
            db.execute(update(LLMUsage).values(tokens=0))
            db.commit()
            if tokens:
                usage.record(db, self.project_id, {"groq": {"tokens": tokens, "calls": 1}})
                db.commit()

    def test_the_daily_cap_is_a_409_at_create_and_pauses_a_running_run(self):
        self.spend_the_day(20000)
        estimate = self.call("POST", self.runs_url("estimate"), 200, json={"branch": "main"}).json()
        self.assertEqual(estimate["blocked"]["reason"], "budget_reached")
        refused = self.start(expect=409)
        self.assertEqual(refused.json()["reason"], "budget_reached")
        self.assertEqual(self.model.calls, [])
        self.spend_the_day(0)
        self.model.tokens = 12000  # two steps spend the day's budget
        run_id = self.run_id(self.start())
        self.work()
        view = self.fetch(run_id)
        self.assertEqual((view["status"], view["status_reason"]), ("paused", "budget_reached"))
        self.assertIsNotNone(view["not_before"])
        sent = len(self.model.calls)
        self.work()
        self.assertEqual(len(self.model.calls), sent)

    def test_a_workspace_with_no_key_is_a_409_not_configured(self):
        bare = create_app(Settings(self.db_url, SECRET, groq_tpm=7000))  # the same database, no key anywhere
        try:
            with TestClient(bare) as client:
                refused = client.post(self.runs_url(), headers=self.owner_headers, json={"branch": "main"})
        finally:
            bare.state.engine.dispose()
        self.assertEqual((refused.status_code, refused.json()["reason"]), (409, "not_configured"))
        self.assertEqual(self.model.calls, [])


class PermissionApiTest(ApiBase):
    """Matrix 11 over HTTP: who may see and change what."""

    def every_route(self, run_id, headers, expect):
        """Each route answers `expect` for these headers (a body the route would accept is sent)."""
        for method, parts, body in (("POST", ("estimate",), {"branch": "main"}), ("POST", (), {"branch": "main"}),
                                    ("GET", (), None), ("GET", (run_id,), None), ("POST", (run_id, "cancel"), None),
                                    ("POST", (run_id, "resume"), {}), ("DELETE", (run_id,), None)):
            with self.subTest(route=f"{method} {'/'.join(parts)}"):
                reply = self.client.request(method, self.runs_url(*parts), headers=headers,
                                            params={"branch": "main"} if method == "GET" and not parts else None,
                                            **({"json": body} if body is not None else {}))
                self.assertEqual(reply.status_code, expect, reply.text)

    def test_an_outsider_gets_404_from_every_route(self):
        run_id = self.run_id(self.start())
        _, outsider = self.register("outsider@example.com", "Outsider")
        self.every_route(run_id, outsider, 404)
        self.assertEqual(self.fetch(run_id)["status"], "queued")  # and nothing they sent changed the run
        self.fetch("no-such-run", expect=404)

    def test_a_person_without_view_memory_or_view_repository_gets_403(self):
        run_id = self.run_id(self.start())
        _, headers = self.member()
        everyone_reads = int(Permission.VIEW_PROJECT | Permission.VIEW_REPOSITORY | Permission.VIEW_MEMORY | Permission.SYNC_REPOSITORY)
        for dropped in (Permission.VIEW_MEMORY, Permission.VIEW_REPOSITORY):
            with self.subTest(dropped=dropped.name), patch("app.permissions.READ_PERMISSIONS", everyone_reads & ~int(dropped)):
                self.every_route(run_id, headers, 403)
        self.assertEqual(self.run_count(), 1)
        self.assertEqual(self.fetch(run_id, headers=headers)["id"], run_id)  # with the rights back they see it

    def test_another_member_cannot_read_a_question_run_but_can_read_a_walkthrough(self):
        question = self.run_id(self.start(question=QUESTION))
        walkthrough = self.run_id(self.start())
        self.work()
        _, headers = self.member()
        self.fetch(question, expect=404, headers=headers)
        view = self.fetch(walkthrough, headers=headers)
        self.assertEqual((view["mine"], view["can_manage"]), (False, False))
        self.assertIn("answer", view)
        listed = self.call("GET", self.runs_url(), 200, headers, params={"branch": "main"}).json()["runs"]
        self.assertEqual([row["id"] for row in listed], [walkthrough])  # the question is not even listed
        self.assertNotIn(QUESTION, json.dumps(listed))

    def test_only_the_runs_author_or_the_workspace_owner_can_cancel_resume_or_delete(self):
        _, author = self.member("author@example.com", "Author")
        _, other = self.member("other@example.com", "Other")
        run_id = self.run_id(self.start(headers=author))
        for method, suffix in (("POST", "cancel"), ("POST", "resume"), ("DELETE", "")):
            with self.subTest(method=method, route=suffix):
                reply = self.client.request(method, self.runs_url(run_id, *([suffix] if suffix else [])), headers=other)
                self.assertEqual(reply.status_code, 403, reply.text)
        self.assertEqual(self.fetch(run_id, headers=other)["status"], "queued")  # still there, still queued
        self.assertEqual(self.call("POST", self.runs_url(run_id, "cancel"), 200, author).json()["status"], "cancelled")
        self.call("DELETE", self.runs_url(run_id), 204, author)
        second = self.run_id(self.start(headers=author))  # the workspace owner may manage a member's run
        self.assertEqual(self.call("POST", self.runs_url(second, "cancel"), 200).json()["status"], "cancelled")
        self.call("DELETE", self.runs_url(second), 204)
        self.assertEqual(self.run_count(), 0)

    def test_a_scope_that_leaves_the_repository_is_a_422_on_every_route_that_takes_one(self):
        for scope in (["../x"], ["a/../b"], ["a\\b"], ["a//b"], [f"folder{n}" for n in range(51)]):
            for url in (self.runs_url("estimate"), self.runs_url()):
                with self.subTest(scope=scope[:2], url=url.rsplit("/", 1)[-1]):
                    self.call("POST", url, 422, json={"branch": "main", "scope": scope})
        self.call("POST", self.runs_url(), 422, json={"branch": "../main"})
        self.call("POST", self.runs_url(), 422, json={"branch": "main", "question": "x"})  # one character is not a question
        self.call("POST", self.runs_url(), 422, json={"branch": "main", "max_files": 0})
        self.call("POST", self.runs_url(), 422, json={"branch": "main", "max_files": 1000})
        self.assertEqual((self.run_count(), self.model.calls), (0, []))

    def test_rights_revoked_mid_run_end_the_run_and_the_member_loses_sight_of_it(self):
        other, headers = self.member()
        run_id = self.run_id(self.start(headers=headers))
        self.work(max_steps=1)
        sent = len(self.model.calls)
        with self.factory() as db:
            db.delete(db.get(Membership, (self.project_id, other["id"])))
            db.commit()
        self.work()
        self.assertEqual(len(self.model.calls), sent)  # nothing more was sent for a person who no longer has access
        self.fetch(run_id, expect=404, headers=headers)
        view = self.fetch(run_id)  # the owner still sees the walkthrough
        self.assertEqual((view["status"], view["status_reason"]), ("failed", "access_revoked"))
        self.call("POST", self.runs_url(run_id, "resume"), 409)  # a revoked run cannot be resumed

    def test_losing_view_memory_mid_run_ends_the_run_though_the_member_stays(self):
        other, headers = self.member()
        run_id = self.run_id(self.start(headers=headers))
        self.work(max_steps=1)
        sent = len(self.model.calls)
        reads = int(Permission.VIEW_PROJECT | Permission.VIEW_REPOSITORY | Permission.SYNC_REPOSITORY)  # still a member, no VIEW_MEMORY
        with patch("app.permissions.READ_PERMISSIONS", reads):
            self.work(max_steps=5)
        view = self.fetch(run_id)
        self.assertEqual((view["status"], view["status_reason"]), ("failed", "access_revoked"))
        self.assertEqual(len(self.model.calls), sent)

    def test_secret_files_are_never_sent_nor_returned(self):
        run_id = self.run_id(self.start())
        self.work()
        view = self.fetch(run_id)
        leaky = next(row for row in view["files"] if row["path"] == "core/leaky.py")
        self.assertEqual((leaky["status"], leaky["skip_reason"]), ("skipped", "secret_value"))
        for call in self.model.calls:
            self.assertNotIn(LEAK, call["system"] + call["user"])
        self.assertNotIn(LEAK, json.dumps(view))
        self.assertNotIn(LEAK, json.dumps(self.call("GET", self.runs_url(), 200, params={"branch": "main"}).json()))


class RunsApiTest(ApiBase):
    """Matrix 15: polling for changes, handing back and joining runs, the limit on active runs."""

    def test_after_rev_returns_only_what_changed_since(self):
        run_id = self.run_id(self.start())
        first = self.fetch(run_id)
        self.assertEqual((len(first["files"]), len(first["parts"])), (8, 2))
        self.work(max_steps=1)
        later = self.fetch(run_id, after_rev=first["rev"])
        self.assertGreater(later["rev"], first["rev"])
        done = {row["path"] for row in later["files"]}
        self.assertTrue(done)
        self.assertLess(len(done), 8)
        self.assertTrue(all(row["status"] == "done" and row["text"] for row in later["files"]))
        self.assertEqual({part["seq"] for part in later["parts"]}, {1})
        again = self.fetch(run_id, after_rev=later["rev"])
        self.assertEqual((again["files"], again["parts"], again["rev"]), ([], [], later["rev"]))  # nothing changed, nothing sent
        self.assertNotIn("answer", again)
        self.work()
        last = self.fetch(run_id, after_rev=later["rev"])
        self.assertTrue(done.isdisjoint(row["path"] for row in last["files"]))  # what was sent before is not sent again
        self.assertEqual((last["status"], last["progress"]["percent"]), ("done", 100))
        self.assertIn("answer", last)
        self.call("GET", self.runs_url(run_id), 422, params={"after_rev": -1})
        self.call("GET", self.runs_url(run_id), 422, params={"after_rev": "soon"})

    def test_an_identical_finished_run_is_handed_back_unless_fresh(self):
        first = self.run_id(self.start(question=QUESTION))
        self.work()
        again = self.start(expect=200, question="  how does   CALIBRATE_flux_capacitor work? ")
        self.assertEqual((self.run_id(again), again.json()["outcome"], again.json()["reused"]), (first, "reused", True))
        self.assertEqual(self.run_count(), 1)
        self.assertEqual(len(self.model.of("final")), 1)  # no second run, no more calls
        fresh = self.start(expect=202, question=QUESTION, fresh=True)
        self.assertNotEqual(self.run_id(fresh), first)
        self.assertEqual(fresh.json()["outcome"], "created")

    def test_an_identical_walkthrough_that_is_still_going_is_joined_even_by_someone_else(self):
        _, headers = self.member()
        first = self.run_id(self.start())
        joined = self.start(expect=200, headers=headers)
        self.assertEqual((self.run_id(joined), joined.json()["outcome"], joined.json()["joined"]), (first, "joined", True))
        self.assertFalse(joined.json()["run"]["mine"])  # it is the owner's run that they now watch
        self.assertEqual(self.run_count(), 1)
        other_scope = self.start(expect=202, headers=headers, scope=["core"])  # a different job is a new run
        self.assertNotEqual(self.run_id(other_scope), first)

    def test_a_question_is_never_joined_by_another_person(self):
        _, headers = self.member()
        mine = self.run_id(self.start(question=QUESTION))
        theirs = self.start(expect=202, headers=headers, question=QUESTION)
        self.assertNotEqual(self.run_id(theirs), mine)

    def test_a_third_active_run_is_a_429_and_a_cancel_makes_room(self):
        first = self.run_id(self.start(question=QUESTION))
        self.start(question="How does store_step1 work?")
        refused = self.start(expect=429, question="How does auth_step2 work?")
        self.assertEqual(refused.json()["reason"], "too_many_runs")
        self.assertIsInstance(refused.json()["detail"], str)
        self.assertEqual(self.run_count(), 2)
        self.call("POST", self.runs_url(first, "cancel"), 200)
        self.start(expect=202, question="How does auth_step2 work?")

    def test_the_limit_is_per_person(self):
        _, headers = self.member()
        self.start(question=QUESTION)
        self.start(question="How does store_step1 work?")
        self.start(expect=202, headers=headers, question=QUESTION)  # the owner's two do not count against a member

    def test_a_scope_with_nothing_indexed_is_a_409_not_synced(self):
        estimate = self.call("POST", self.runs_url("estimate"), 200, json={"branch": "main", "scope": ["no/such/folder"]}).json()
        self.assertEqual(estimate["blocked"]["reason"], "not_synced")
        refused = self.start(expect=409, scope=["no/such/folder"])
        self.assertEqual(refused.json()["reason"], "not_synced")
        self.assertEqual(self.run_count(), 0)


if __name__ == "__main__":
    unittest.main()
