"""The workspace AI policy (WP-B10, S-03): an owner can stop DevHive from sending the workspace's code to outside AI.

The proof is on the wire, not in the status text. Every test that turns a switch off runs inside `Outside`, which
patches the provider HTTP call (`httpx.post`) and, as a second net, the raw transport under every `httpx` client,
and then asserts that nothing at all was sent to Groq or Gemini. Each such test has a twin with the default policy
that shows the same action does reach the provider, so an empty record means the policy held and not that the
action never sent anything.
"""

import os
import tempfile
import time
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app import explain_runs, llm, providers, scheduler, summaries
from app.config import Settings
from app.main import create_app
from app.models import AnswerCache, AuditEvent, FileMeta, RepoGuide, Repository, User, WorkspaceSettings
from app.router import Plan, is_local, workspace_policy
from app.scheduler import run_due_sync
from helpers import give_github_token
from test_insights import InsightGitHub, StubUser

SECRET = "testing-secret-at-least-32-characters-long"
GROQ_KEY = "gsk_ai_policy_workspace_key_1234567890abc"
GEMINI_KEY = "AIza" + "a1B2c3D4e5" * 3 + "xyz12"
PASSWORD = "very-long-test-password"
DUE = datetime(2026, 10, 17, 20, 31, tzinfo=timezone.utc)  # Sunday, 02:01 India time (the weekly sync is due)
LOCAL_CHAT = "http://127.0.0.1:11434/api/chat"
KEYED = {"groq_api_key": GROQ_KEY, "gemini_api_key": GEMINI_KEY, "groq_tpm": 60000}
LOCAL = {"ollama_model": "fake-model"}
QUESTION = "How does detectFaces work?"
BROAD = "What does each folder do?"


def groq_reply(text="It detects faces [S1]."):
    return httpx.Response(200, request=httpx.Request("POST", providers.GROQ_URL),
                          json={"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 100}})


def local_reply(text="Answered here [S1]."):
    return httpx.Response(200, request=httpx.Request("POST", LOCAL_CHAT),
                          json={"model": "fake-model", "message": {"role": "assistant", "content": text}, "done": True,
                                "done_reason": "stop", "prompt_eval_count": 50, "eval_count": 20})


def reply_by_url(url, **kwargs):
    """The fake provider side: the local model on its own address, a remote model everywhere else."""
    prompt = kwargs["json"]["messages"][-1]["content"] if "messages" in kwargs.get("json", {}) else ""
    if url.endswith("/api/chat"):
        text = "src/detect.cpp | Finds faces here." if prompt.startswith("###") else "Answered here [S1]."
        return local_reply(text)
    if prompt.startswith("###"):
        return groq_reply("src/detect.cpp | Finds faces far away.")
    return groq_reply()


class Outside:
    """Everything that could leave this process, recorded. Use as a context manager.

    `urls` are the provider calls (the patched `httpx.post`); `raw` are requests that reached any httpx transport,
    which should be none, because the fake GitHub never makes one and the provider call is patched above it.
    """
    def __init__(self, reply=reply_by_url):
        self.urls: list[str] = []
        self.raw: list[str] = []
        self.reply = reply
        self.stack = ExitStack()

    def __enter__(self):
        def post(url, **kwargs):
            self.urls.append(url)
            return self.reply(url, **kwargs)

        def transport(_self, request):
            self.raw.append(str(request.url))
            raise httpx.ConnectError("blocked by the test", request=request)

        self.stack.enter_context(patch("app.providers.httpx.post", side_effect=post))
        self.stack.enter_context(patch.object(httpx.HTTPTransport, "handle_request", autospec=True, side_effect=transport))
        return self

    def __exit__(self, *exc):
        self.stack.close()

    @property
    def remote(self) -> list[str]:
        return [url for url in self.urls if not url.endswith("/api/chat")] + self.raw

    @property
    def local(self) -> list[str]:
        return [url for url in self.urls if url.endswith("/api/chat")]


class PolicyBase(unittest.TestCase):
    """An owner, a synced two-file repository, and one person for each other role. Keys for Groq and Gemini are set."""
    options: dict = dict(KEYED)

    def setUp(self):
        providers.BUCKETS["groq"].clear()
        providers.BUCKETS["gemini"].clear()
        llm._calls.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        self.patches = [patch("app.routes.auth.GitHubClient", InsightGitHub),
                        patch("app.routes.repositories.GitHubClient", InsightGitHub)]
        for item in self.patches:
            item.start()
        self.apps, self.clients = [], []
        self.app, self.client = self.make_app(**self.options)
        self.owner, self.owner_h = self.register("owner@example.com", "Olive Owner")
        self.project_id = self.client.post("/projects", headers=self.owner_h, json={"name": "Demo"}).json()["id"]
        give_github_token(self.app, self.owner["id"], "owner-github-token-with-many-characters")
        roles = {r["name"]: r["id"] for r in self.client.get(f"/projects/{self.project_id}/roles", headers=self.owner_h).json()}
        self.repo_id = self.client.post(f"/projects/{self.project_id}/repositories", headers=self.owner_h,
                                        json={"github_owner": "team", "github_name": "alpha"}).json()["id"]
        synced = self.client.post(f"/repositories/{self.repo_id}/sync", headers=self.owner_h,
                                  params={"branch": "main", "limit": 50})
        self.assertEqual(synced.status_code, 200, synced.text)
        self.people = {}
        for role in ("Admin", "Member", "Viewer"):
            user, headers = self.register(f"{role.lower()}@example.com", f"The {role}")
            added = self.client.post(f"/projects/{self.project_id}/people", headers=self.owner_h,
                                     json={"email": user["email"], "role_id": roles[role]})
            self.assertEqual(added.status_code, 201, added.text)
            self.people[role] = headers
        self.outsider = self.register("outsider@example.com", "Otto Outsider")[1]

    def tearDown(self):
        for client in self.clients:
            client.close()
        for item in self.patches:
            item.stop()
        for app in self.apps:
            app.state.engine.dispose()
        self.tmp.cleanup()

    def make_app(self, **options):
        """An app over this test's database with its own settings (the same data, another configuration)."""
        app = create_app(Settings(self.db_url, SECRET, **options))
        client = TestClient(app)
        self.apps.append(app)
        self.clients.append(client)
        return app, client

    def register(self, email, name):
        response = self.client.post("/auth/register", json={"email": email, "name": name, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["user"], {"Authorization": "Bearer " + response.json()["token"]}

    def set_policy(self, answers=True, summaries=True, headers=None, expect=200):
        response = self.client.put(f"/projects/{self.project_id}/ai-policy", headers=headers or self.owner_h,
                                   json={"remote_answers": answers, "remote_summaries": summaries})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def get_policy(self, headers=None):
        response = self.client.get(f"/projects/{self.project_id}/ai", headers=headers or self.owner_h)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["policy"]

    def chat(self, message=QUESTION, client=None, **extra):
        reply = (client or self.client).post(f"/repositories/{self.repo_id}/chat", headers=self.owner_h,
                                             json={"branch": "main", "message": message, **extra})
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()

    def audit(self, action):
        with self.app.state.session_factory() as db:
            return db.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.created_at)).all()


class PolicyEndpointTest(PolicyBase):
    def test_every_workspace_starts_allowed_with_no_row_stored(self):
        self.assertEqual(self.get_policy(), {"remote_answers": True, "remote_summaries": True, "can_change": True})
        with self.app.state.session_factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(WorkspaceSettings)), 0)
            self.assertEqual(workspace_policy(db, self.project_id), (True, True))
            self.assertEqual(workspace_policy(db, "no-such-workspace"), (True, True))

    def test_the_owner_changes_it_and_gets_the_policy_back(self):
        response = self.client.put(f"/projects/{self.project_id}/ai-policy", headers=self.owner_h,
                                   json={"remote_answers": False, "remote_summaries": True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"remote_answers": False, "remote_summaries": True, "can_change": True})
        self.assertEqual(self.get_policy(), {"remote_answers": False, "remote_summaries": True, "can_change": True})
        with self.app.state.session_factory() as db:
            row = db.get(WorkspaceSettings, self.project_id)
            self.assertEqual((row.remote_answers, row.remote_summaries, row.updated_by), (False, True, self.owner["id"]))
            self.assertIsNotNone(row.updated_at)
            self.assertEqual(workspace_policy(db, self.project_id), (False, True))

    def test_the_two_switches_are_independent_and_a_second_change_updates_the_same_row(self):
        self.set_policy(answers=True, summaries=False)
        self.assertEqual(self.get_policy()["remote_summaries"], False)
        self.assertEqual(self.get_policy()["remote_answers"], True)
        self.set_policy(answers=False, summaries=False)
        self.set_policy(answers=True, summaries=True)
        self.assertEqual(self.get_policy(), {"remote_answers": True, "remote_summaries": True, "can_change": True})
        with self.app.state.session_factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(WorkspaceSettings)), 1)

    def test_a_change_is_audited_as_a_security_event_with_who_and_what(self):
        self.set_policy(answers=False, summaries=True)
        self.set_policy(answers=False, summaries=False)
        rows = self.audit("ai_policy.update")
        self.assertEqual(len(rows), 2)
        first = rows[0]
        self.assertEqual((first.project_id, first.actor_id, first.allowed, first.detail),
                         (self.project_id, self.owner["id"], True, "answers=false;summaries=true"))
        self.assertEqual(rows[1].detail, "answers=false;summaries=false")
        shown = [row for row in self.client.get(f"/projects/{self.project_id}/audit", headers=self.owner_h).json()
                 if row["action"] == "ai_policy.update"]
        self.assertEqual([row["detail"] for row in shown], ["answers=false;summaries=false", "answers=false;summaries=true"])

    def test_only_the_owner_may_change_it(self):
        for role in ("Admin", "Member", "Viewer"):
            self.set_policy(False, False, headers=self.people[role], expect=403)
        self.set_policy(False, False, headers=self.outsider, expect=404)
        anonymous = self.client.put(f"/projects/{self.project_id}/ai-policy", json={"remote_answers": False, "remote_summaries": False})
        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(self.client.put("/projects/no-such/ai-policy", headers=self.owner_h,
                                         json={"remote_answers": False, "remote_summaries": False}).status_code, 404)
        self.assertEqual(self.get_policy(), {"remote_answers": True, "remote_summaries": True, "can_change": True})
        with self.app.state.session_factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(WorkspaceSettings)), 0)
        self.assertEqual(self.audit("ai_policy.update"), [])  # a refused change is not a change
        refused = self.audit("manage_permissions")  # the owner-only guard writes its own denial rows
        self.assertEqual(len(refused), 3)
        self.assertTrue(all(row.allowed is False for row in refused))

    def test_everyone_in_the_workspace_can_read_it_and_only_the_owner_is_told_they_can_change_it(self):
        self.set_policy(answers=False, summaries=True)
        for role in ("Admin", "Member", "Viewer"):
            self.assertEqual(self.get_policy(self.people[role]),
                             {"remote_answers": False, "remote_summaries": True, "can_change": False}, role)
        self.assertEqual(self.client.get(f"/projects/{self.project_id}/ai", headers=self.outsider).status_code, 404)

    def test_a_body_that_is_not_two_booleans_is_refused(self):
        for body in ({}, {"remote_answers": False}, {"remote_answers": "maybe", "remote_summaries": True}):
            response = self.client.put(f"/projects/{self.project_id}/ai-policy", headers=self.owner_h, json=body)
            self.assertEqual(response.status_code, 422, body)
        self.assertEqual(self.get_policy()["remote_answers"], True)


class AskPolicyTest(PolicyBase):
    def test_default_policy_calls_the_provider_once(self):
        with Outside() as outside:
            answer = self.chat()
        self.assertEqual(answer["llm_status"], "ok")
        self.assertEqual(len(outside.urls), 1)
        self.assertEqual(outside.urls[0], providers.GROQ_URL)
        self.assertEqual(answer["llm_provider"], "groq")

    def test_answers_off_sends_nothing_and_says_so(self):
        _, keyless = self.make_app()
        plain = self.chat(client=keyless)  # what the no-AI path writes on its own
        self.assertEqual(plain["llm_status"], "not_configured")
        self.set_policy(answers=False, summaries=True)
        with Outside() as outside:
            answer = self.chat()
        self.assertEqual((outside.urls, outside.raw), ([], []))
        self.assertEqual(answer["llm_status"], "workspace_off")
        self.assertEqual(answer["answer"], plain["answer"])  # the extractive answer, word for word
        self.assertIn("detectFaces", answer["answer"])
        self.assertEqual(answer["retrieval"]["llm_calls"], 0)
        self.assertNotIn("llm_provider", answer)
        self.assertEqual(answer["trace"]["llm_status"], "workspace_off")
        self.assertEqual(answer["trace"]["tokens"], 0)
        self.assertIsNone(answer["trace"]["provider"])
        self.assertEqual(answer["trace"]["routed"], "ai")  # the question wanted a model; none was allowed to see it
        listed = self.client.get(f"/repositories/{self.repo_id}/questions", headers=self.owner_h,
                                 params={"branch": "main"}).json()["questions"]
        self.assertEqual(listed[0]["llm_status"], "workspace_off")
        self.assertEqual(self.get_policy()["remote_answers"], False)

    def test_no_depth_sends_anything_including_the_search_hint(self):
        # High first asks a fast model to widen the search (a second outside call), then answers.
        for depth, minimum in (("low", 1), ("medium", 1), ("high", 2)):
            with self.subTest(depth=depth, policy="default"):
                providers.BUCKETS["groq"].clear()
                with Outside() as outside:
                    answer = self.chat(f"How does detectFaces work? ({depth} default)", depth=depth)
                self.assertGreaterEqual(len(outside.urls), minimum)
                self.assertEqual(answer["llm_status"], "ok")
        self.set_policy(answers=False, summaries=True)
        for depth in ("low", "medium", "high"):
            with self.subTest(depth=depth, policy="answers off"):
                providers.BUCKETS["groq"].clear()
                with Outside() as outside:
                    answer = self.chat(f"How does detectFaces work? ({depth} off)", depth=depth)
                self.assertEqual((outside.urls, outside.raw), ([], []))
                self.assertEqual(answer["llm_status"], "workspace_off")
                self.assertIn("detectFaces", answer["answer"])
                self.assertFalse(answer["trace"]["hint_used"])

    def test_a_very_high_question_is_refused_and_sends_nothing_whatever_the_policy(self):
        # Deepest runs as an explain run now (test_explain_runs.PolicyTest checks that one); /chat refuses it.
        for answers in (True, False):
            self.set_policy(answers=answers, summaries=True)
            with Outside() as outside:
                started = self.client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_h,
                                           json={"branch": "main", "message": BROAD, "depth": "very_high"})
            self.assertEqual(started.status_code, 422, started.text)
            self.assertIn("explain-runs", started.json()["detail"])
            self.assertEqual((outside.urls, outside.raw), ([], []))

    def test_a_file_question_sends_nothing_either(self):
        # A file the last sync did not index is read live and sent to the model as evidence (read_file_answer, via /chat).
        route = f"/repositories/{self.repo_id}/chat"
        body = {"branch": "main", "path": "src/other.cpp", "message": "What does this file do?"}
        with Outside() as outside:
            reply = self.client.post(route, headers=self.owner_h, json=body)
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(reply.json()["llm_status"], "ok")
        self.assertEqual(reply.json()["tool_used"], "inspect_file")
        self.assertGreaterEqual(len(outside.urls), 1)
        self.set_policy(answers=False, summaries=True)
        with Outside() as outside:
            reply = self.client.post(route, headers=self.owner_h, json=body)
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(reply.json()["llm_status"], "workspace_off")
        self.assertIn("src/other.cpp", reply.json()["answer"])  # the plain summary of the file
        self.assertEqual((outside.urls, outside.raw), ([], []))

    def test_the_answer_cache_is_emptied_and_a_policy_answer_is_not_cached(self):
        with Outside() as outside:
            first = self.chat()  # cached: the policy was on
        self.assertEqual((first["llm_status"], len(outside.urls)), ("ok", 1))
        self.set_policy(answers=False, summaries=True)  # WP-B12: turning answers off deletes this workspace's saved answers
        with Outside() as outside:
            again = self.chat()  # same question: the old AI text is gone, so this is the no-AI answer, nothing sent
            other = self.chat("Explain how drawBoxes works step by step")  # a new question: no model may see it
        self.assertEqual((outside.urls, outside.raw), ([], []))
        self.assertNotIn("cached", again)
        self.assertEqual(again["llm_status"], "workspace_off")
        self.assertEqual(other["llm_status"], "workspace_off")
        with self.app.state.session_factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(AnswerCache)), 0)  # nothing was saved under the policy
        self.set_policy(answers=True, summaries=True)
        with Outside() as outside:
            back = self.chat("Explain how drawBoxes works step by step")
        self.assertEqual(back["llm_status"], "ok")  # allowing it again gives a real answer, not the stored fallback
        self.assertEqual(len(outside.urls), 1)

    def test_summaries_off_does_not_stop_answers(self):
        self.set_policy(answers=True, summaries=False)
        with Outside() as outside:
            answer = self.chat()
        self.assertEqual(answer["llm_status"], "ok")
        self.assertEqual(len(outside.urls), 1)

    def test_no_keys_at_all_is_still_not_configured_not_workspace_off(self):
        _, keyless = self.make_app()
        self.assertEqual(self.chat(client=keyless)["llm_status"], "not_configured")
        self.set_policy(answers=False, summaries=False)
        self.assertEqual(self.chat("Explain how drawBoxes works", client=keyless)["llm_status"], "not_configured")


class LocalModelStillWorksTest(PolicyBase):
    options = {**KEYED, **LOCAL, "local_tasks": ("answer_medium", "rewrite")}

    def ready(self, value=True):
        patcher = patch("app.local_models.is_ready", return_value=value)
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_the_local_model_answers_when_outside_ai_is_off(self):
        self.ready()
        self.set_policy(answers=False, summaries=False)
        with Outside() as outside:
            answer = self.chat()
        self.assertEqual(answer["llm_status"], "ok")
        self.assertEqual(answer["llm_provider"], "ollama")
        self.assertEqual(outside.remote, [])
        self.assertEqual(outside.local, [LOCAL_CHAT])
        self.assertTrue(outside.urls[0].endswith("/api/chat"))
        self.assertEqual(answer["trace"]["provider"], "ollama")

    def test_with_the_default_policy_the_same_local_model_still_goes_first(self):
        self.ready()
        with Outside() as outside:
            answer = self.chat()
        self.assertEqual((answer["llm_provider"], outside.urls), ("ollama", [LOCAL_CHAT]))

    def test_the_hint_may_use_the_local_model_but_never_an_outside_one(self):
        self.ready()
        self.set_policy(answers=False, summaries=True)
        with Outside() as outside:
            answer = self.chat("How does detectFaces work? (high)", depth="high")
        self.assertEqual(outside.remote, [])
        self.assertEqual(answer["llm_status"], "workspace_off")  # answer_high has no local model, so the code summary stands
        self.assertEqual(outside.local, [LOCAL_CHAT])  # only the hint, asked of the model on this machine

    def test_a_local_task_that_fails_stops_there_and_never_falls_back_to_outside_ai(self):
        self.ready()
        self.set_policy(answers=False, summaries=True)
        down = lambda url, **kwargs: httpx.Response(500, request=httpx.Request("POST", url))  # noqa: E731
        with Outside(reply=down) as outside:
            answer = self.chat()
        self.assertEqual(outside.remote, [])
        self.assertEqual(outside.local, [LOCAL_CHAT])
        self.assertEqual(answer["llm_status"], "unavailable")
        self.assertIn("detectFaces", answer["answer"])

    def test_a_stopped_local_model_leaves_the_workspace_off_answer(self):
        self.ready(False)
        self.set_policy(answers=False, summaries=True)
        with Outside() as outside:
            answer = self.chat()
        self.assertEqual((outside.urls, outside.raw), ([], []))
        self.assertEqual(answer["llm_status"], "workspace_off")

    def test_the_default_routes_are_unchanged_for_a_workspace_with_no_policy_row(self):
        self.ready()
        with self.app.state.session_factory() as db:
            plan = Plan(db, self.app.state.settings, db.get(User, self.owner["id"]))
            self.assertTrue(plan.remote)
            self.assertEqual([r.provider.name for r in plan.routes("answer_medium")], ["ollama", "groq", "gemini"])
            self.assertEqual([r.provider.name for r in plan.routes("answer_high")], ["gemini", "groq"])


class ExplainStub:
    """A database stand-in: one workspace row with the given policy and nothing else (no credentials, no usage)."""
    def __init__(self, answers=True, summaries=True):
        self.row = SimpleNamespace(remote_answers=answers, remote_summaries=summaries)
        self.added = []

    def get(self, model, key):
        return self.row if model is WorkspaceSettings else None

    def add(self, row):
        self.added.append(row)

    def get_bind(self):  # usage.record asks which database this is; a stand-in is neither SQLite nor Postgres
        return SimpleNamespace(dialect=SimpleNamespace(name="stand-in"))


class ExplainStepsPolicyTest(unittest.TestCase):
    """The model calls of an explain run (a folding step and the final step), one by one, under each policy.

    These replace the map and reduce tests of the old in-memory Deepest. The same facts hold: with outside AI
    off nothing leaves, a local model may do the job, and the policy is read from the workspace."""

    def setUp(self):
        providers.BUCKETS["groq"].clear()
        providers.BUCKETS["gemini"].clear()

    def context(self):
        return explain_runs.RunContext("run-1", "walkthrough", "", "Overview of the code.", [], {})

    def fold(self, db, settings, outside, final=False):
        """One folding step (or the final step) through a plan built the way the worker builds it."""
        project = SimpleNamespace(id="workspace-1")
        plan = explain_runs.router_plan_for(db, settings, StubUser(), project)
        spec = explain_runs.PartSpec(1, 1, "reduce", 1, "(final)" if final else "api", "Notes", [])
        inputs = [{"title": "api/routes.py", "label": "S1", "text": "Routes requests [S1]."}]
        with outside:
            return explain_runs.run_fold_part(plan, self.context(), spec, inputs, effort="low")

    def reply(self, url, **kwargs):
        return groq_reply("These files work together [S1].")

    def test_default_policy_lets_a_folding_step_and_the_final_step_go_outside(self):
        settings = Settings("sqlite://", SECRET, **KEYED)
        for final in (False, True):
            outside = Outside(reply=self.reply)
            outcome = self.fold(ExplainStub(), settings, outside, final)
            self.assertEqual(outcome.status, "ok")
            self.assertEqual(len(outside.urls), 1)
            self.assertEqual(outcome.provider, "gemini")  # the reduce job tries Gemini first
        self.assertIsNone(explain_runs.policy_refusal(ExplainStub(), settings, StubUser(), SimpleNamespace(id="workspace-1")))

    def test_answers_off_sends_no_step_request_and_the_policy_names_the_refusal(self):
        settings = Settings("sqlite://", SECRET, **KEYED)
        outside = Outside(reply=self.reply)
        outcome = self.fold(ExplainStub(answers=False), settings, outside)
        self.assertEqual((outside.urls, outside.raw), ([], []))
        self.assertEqual(outcome.status, "not_configured")
        refusal = explain_runs.policy_refusal(ExplainStub(answers=False), settings, StubUser(), SimpleNamespace(id="workspace-1"))
        self.assertEqual((refusal.status, refusal.reason), (409, "workspace_off"))

    def test_summaries_off_does_not_touch_the_steps(self):
        settings = Settings("sqlite://", SECRET, **KEYED)
        outcome = self.fold(ExplainStub(summaries=False), settings, Outside(reply=self.reply))
        self.assertEqual(outcome.status, "ok")

    def test_a_local_model_does_the_folding_when_outside_ai_is_off(self):
        settings = Settings("sqlite://", SECRET, **KEYED, **LOCAL, local_tasks=("map", "reduce"))
        outside = Outside(reply=lambda url, **kw: local_reply("These files work together [S1]."))
        with patch("app.local_models.is_ready", return_value=True):
            outcome = self.fold(ExplainStub(answers=False), settings, outside)
            refusal = explain_runs.policy_refusal(ExplainStub(answers=False), settings, StubUser(), SimpleNamespace(id="workspace-1"))
        self.assertEqual(outside.remote, [])
        self.assertEqual(len(outside.local), 1)
        self.assertEqual((outcome.status, outcome.provider), ("ok", "ollama"))
        self.assertIsNone(refusal)  # a local route exists, so the run may start

    def test_a_local_model_that_is_not_set_up_for_the_job_ends_in_the_policy_refusal_not_an_outside_call(self):
        settings = Settings("sqlite://", SECRET, **KEYED, **LOCAL, local_tasks=("answer_low",))
        outside = Outside(reply=self.reply)
        with patch("app.local_models.is_ready", return_value=True):
            outcome = self.fold(ExplainStub(answers=False), settings, outside)
            refusal = explain_runs.policy_refusal(ExplainStub(answers=False), settings, StubUser(), SimpleNamespace(id="workspace-1"))
        self.assertEqual(outside.urls, [])
        self.assertEqual(outcome.status, "not_configured")
        self.assertEqual(refusal.reason, "workspace_off")


class PlanTest(unittest.TestCase):
    class Db:
        """Records every credential lookup, so a test can see whether a remote key was even read."""
        def __init__(self):
            self.lookups = []

        def get(self, model, key):
            self.lookups.append(key)
            return None

    def plan(self, remote, **extra):
        db = self.Db()
        settings = Settings("sqlite://", SECRET, **{**KEYED, **LOCAL, "local_tasks": ("answer_medium",), **extra})
        return Plan(db, settings, SimpleNamespace(id="person"), remote=remote), db

    def test_only_a_provider_that_runs_here_counts_as_local(self):
        self.assertTrue(is_local(providers.OLLAMA))
        self.assertFalse(is_local(providers.GROQ))
        self.assertFalse(is_local(providers.GEMINI))

    def test_remote_false_keeps_only_local_routes_and_never_reads_an_outside_key(self):
        with patch("app.local_models.is_ready", return_value=True):
            plan, db = self.plan(remote=False)
            self.assertEqual([r.provider.name for r in plan.routes("answer_medium")], ["ollama"])
            self.assertEqual(plan.routes("answer_high"), [])
            self.assertEqual(plan.routes("map"), [])
            self.assertEqual(db.lookups, [])  # not even a personal key was looked up
            self.assertTrue(plan.configured())
            allowed, _ = self.plan(remote=True)
            self.assertEqual([r.provider.name for r in allowed.routes("answer_medium")], ["ollama", "groq", "gemini"])

    def test_remote_false_is_not_configured_without_a_ready_local_task(self):
        with patch("app.local_models.is_ready", return_value=False):
            self.assertFalse(self.plan(remote=False)[0].configured())
            self.assertTrue(self.plan(remote=True)[0].configured())
        with patch("app.local_models.is_ready", return_value=True):
            self.assertFalse(self.plan(remote=False, local_tasks=())[0].configured())
            self.assertTrue(self.plan(remote=True, local_tasks=())[0].configured())  # the keys still count when allowed

    def test_asking_a_plan_with_no_local_route_makes_no_call(self):
        plan, _ = self.plan(remote=False)
        with Outside() as outside, patch("app.local_models.is_ready", return_value=False):
            self.assertEqual(plan.ask("answer_medium", "system", "prompt", 100, "low"), (None, "not_configured"))
        self.assertEqual((outside.urls, outside.raw), ([], []))
        self.assertEqual(plan.budget_tpm("answer_medium"), plan.settings.groq_tpm)  # sizing falls back, no crash


class SummaryPolicyTest(PolicyBase):
    """The background summary pass: when called directly, after a sync, and from the weekly sync."""

    def upgrade(self, **settings):
        with self.app.state.session_factory() as db:
            outcome = summaries.upgrade(db, Settings(self.db_url, SECRET, **{**KEYED, **settings}),
                                        db.get(User, self.owner["id"]), db.get(Repository, self.repo_id), "main")
            db.commit()
        return outcome

    def source(self, path="src/detect.cpp"):
        with self.app.state.session_factory() as db:
            return db.get(FileMeta, (self.repo_id, "main", path)).summary_source

    def guide_source(self):
        with self.app.state.session_factory() as db:
            return db.get(RepoGuide, (self.repo_id, "main")).source

    def wait_for_threads(self):
        end = time.monotonic() + 30
        while summaries._RUNNING and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(summaries._RUNNING, set())

    def test_default_policy_writes_summaries_with_an_outside_model(self):
        with Outside() as outside:
            outcome = self.upgrade()
        self.assertGreaterEqual(outcome["calls"], 1)
        self.assertGreaterEqual(len(outside.remote), 1)
        self.assertEqual(self.source(), "ai")

    def test_summaries_off_calls_nothing_and_leaves_the_code_derived_text(self):
        self.set_policy(answers=True, summaries=False)
        with Outside() as outside:
            outcome = self.upgrade()
        self.assertEqual((outside.urls, outside.raw), ([], []))
        self.assertEqual(outcome, {"files": 0, "folders": 0, "guide": False, "calls": 0})
        self.assertEqual(self.source(), "extractive")
        self.assertNotEqual(self.guide_source(), "ai")

    def test_answers_off_does_not_stop_summaries(self):
        self.set_policy(answers=False, summaries=True)
        with Outside() as outside:
            outcome = self.upgrade()
        self.assertGreaterEqual(outcome["calls"], 1)
        self.assertGreaterEqual(len(outside.remote), 1)

    def test_summaries_off_still_lets_a_local_model_write_them(self):
        self.set_policy(answers=True, summaries=False)
        with Outside() as outside, patch("app.local_models.is_ready", return_value=True):
            outcome = self.upgrade(**LOCAL, local_tasks=("summarize",))
        self.assertEqual(outside.remote, [])
        self.assertGreaterEqual(len(outside.local), 1)
        self.assertEqual(outcome["files"], 1)
        self.assertEqual(self.source(), "ai")

    def sync_with_summaries(self, outside):
        """Sync through the route with the background pass enabled, and wait for that pass to finish."""
        _, client = self.make_app(**{**KEYED, "summaries_enabled": True})
        seen = []
        real = summaries.upgrade

        def spy(*args, **kwargs):
            outcome = real(*args, **kwargs)
            seen.append(outcome)
            return outcome

        with outside, patch("app.summaries.upgrade", side_effect=spy):
            reply = client.post(f"/repositories/{self.repo_id}/sync", headers=self.owner_h,
                                params={"branch": "main", "limit": 50})
            self.assertEqual(reply.status_code, 200, reply.text)
            self.wait_for_threads()
        return seen

    def test_the_pass_after_a_manual_sync_makes_no_outside_request_when_summaries_are_off(self):
        self.set_policy(answers=True, summaries=False)
        outside = Outside()
        seen = self.sync_with_summaries(outside)
        self.assertEqual(len(seen), 1)  # the pass did run: it was asked, and it stopped before any call
        self.assertEqual(seen[0]["calls"], 0)
        self.assertEqual((outside.urls, outside.raw), ([], []))
        self.assertEqual(self.source(), "extractive")

    def test_the_pass_after_a_manual_sync_does_call_out_by_default(self):
        outside = Outside()
        seen = self.sync_with_summaries(outside)
        self.assertEqual(len(seen), 1)
        self.assertGreaterEqual(len(outside.remote), 1)
        self.assertEqual(self.source(), "ai")

    def weekly(self, outside):
        """Run the weekly sync that is due now, with summaries enabled, and wait for the passes it starts."""
        settings = Settings(self.db_url, SECRET, **KEYED, summaries_enabled=True, weekly_sync_enabled=True)
        started, seen = [], []
        real_schedule, real_upgrade = scheduler.schedule_upgrade, summaries.upgrade

        def schedule(*args, **kwargs):
            thread = real_schedule(*args, **kwargs)
            started.append(thread)
            return thread

        def spy(*args, **kwargs):
            outcome = real_upgrade(*args, **kwargs)
            seen.append(outcome)
            return outcome

        with outside, patch("app.scheduler.schedule_upgrade", side_effect=schedule), \
                patch("app.summaries.upgrade", side_effect=spy):
            self.assertTrue(run_due_sync(self.app.state.session_factory, settings, DUE))
            for thread in started:
                if thread is not None:
                    thread.join(30)
            self.wait_for_threads()
        return started, seen

    def test_the_weekly_sync_makes_no_outside_request_when_summaries_are_off(self):
        self.set_policy(answers=True, summaries=False)
        outside = Outside()
        started, seen = self.weekly(outside)
        self.assertTrue(started and all(started))  # the weekly run did start the pass for the branch
        self.assertEqual([outcome["calls"] for outcome in seen], [0])
        self.assertEqual((outside.urls, outside.raw), ([], []))
        self.assertEqual(self.source(), "extractive")

    def test_the_weekly_sync_does_call_out_by_default(self):
        outside = Outside()
        started, seen = self.weekly(outside)
        self.assertTrue(started and all(started))
        self.assertGreaterEqual(sum(outcome["calls"] for outcome in seen), 1)
        self.assertGreaterEqual(len(outside.remote), 1)
        self.assertEqual(self.source(), "ai")

    def test_a_workspace_that_forbids_it_does_not_hold_back_another_workspace(self):
        # Two workspaces on one server: the policy is per workspace, not global.
        project = self.client.post("/projects", headers=self.owner_h, json={"name": "Second"}).json()["id"]
        other = self.client.post(f"/projects/{project}/repositories", headers=self.owner_h,
                                 json={"github_owner": "team", "github_name": "beta"}).json()["id"]
        self.client.post(f"/repositories/{other}/sync", headers=self.owner_h, params={"branch": "main", "limit": 50})
        self.set_policy(answers=True, summaries=False)  # forbids the first workspace only
        with Outside() as outside, self.app.state.session_factory() as db:
            summaries.upgrade(db, Settings(self.db_url, SECRET, **KEYED), db.get(User, self.owner["id"]),
                              db.get(Repository, self.repo_id), "main")
            self.assertEqual(outside.remote, [])
            outcome = summaries.upgrade(db, Settings(self.db_url, SECRET, **KEYED), db.get(User, self.owner["id"]),
                                        db.get(Repository, other), "main")
            self.assertGreaterEqual(outcome["calls"], 1)
            self.assertGreaterEqual(len(outside.remote), 1)


if __name__ == "__main__":
    unittest.main()
