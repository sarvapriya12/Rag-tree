"""The question log, ratings, deletion and the answer trace (WP-B05).

Questions are private to the person who asked them. The privacy tests ask as several people (two members and an
outsider) and check that nobody reads, rates or deletes another's row, that an outsider gets 404, and that the stored
row holds no answer text, no code and no key. The failure tests make the database refuse the side records and check
the answer is still returned.
"""

import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from app import llm, providers
from app.config import Settings
from app.main import create_app
from app.models import AuditEvent, QuestionLog, Repository
from app.routes.questions import commit_or_skip
from helpers import give_github_token
from test_insights import CPP, HEADER, InsightGitHub

SECRET = "testing-secret-at-least-32-characters-long"
GROQ_KEY = "gsk_question_log_key_1234567890abcdef"
MARKER = "ZEBRA-ANSWER-MARKER"
TRACE_KEYS = {"intent", "routed", "depth", "scope", "scope_files", "candidates", "ranked", "windows", "folders_in_scope",
              "folders_covered", "folders_with_code", "top_score", "evidence_chars", "expansion", "hint_used",
              "rerank_attempted", "intent_model", "provider", "local", "llm_status", "llm_calls", "tokens", "citations",
              "cached", "duration_ms", "coverage"}
COVERAGE_KEYS = {"indexed_files", "eligible_files", "file_cap", "partial", "reasons", "known"}
LISTED_KEYS = {"id", "run_id", "question", "branch", "depth", "scope", "intent", "routed", "llm_status", "provider", "cached",
               "rating", "created_at"}
UTIL = "int helper();"


class ThreeFiles(InsightGitHub):
    """The insight repository plus a third file, so a cap of one file leaves two eligible files unindexed."""

    def tree(self, owner, name, sha):
        base = super().tree(owner, name, sha)
        base["tree"].append({"path": "src/util.h", "type": "blob", "size": len(UTIL)})
        return base

    def archive(self, owner, name, sha):
        return {**super().archive(owner, name, sha), "src/util.h": UTIL}


def groq_reply(text=f"It detects faces 【S1†L1】. {MARKER}"):
    return httpx.Response(200, request=httpx.Request("POST", llm.GROQ_URL),
                          json={"choices": [{"message": {"content": text}}]})


class QuestionBase(unittest.TestCase):
    options: dict = {"groq_api_key": GROQ_KEY, "groq_model": "openai/gpt-oss-120b", "groq_tpm": 60000}

    def setUp(self):
        providers.BUCKETS["groq"].clear()
        llm._calls.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        self.patches = [patch("app.routes.auth.GitHubClient", ThreeFiles),
                        patch("app.routes.repositories.GitHubClient", ThreeFiles)]
        for item in self.patches:
            item.start()
        self.app = create_app(Settings(self.db_url, SECRET, **self.options))
        self.client = TestClient(self.app)
        self.owner, self.owner_headers = self.register("owner@example.com", "Owner")
        self.project_id = self.client.post("/projects", headers=self.owner_headers, json={"name": "Demo"}).json()["id"]
        give_github_token(self.app, self.owner["id"], "owner-github-token-with-many-characters")
        self.repo_id = self.link("alpha")
        synced = self.client.post(f"/repositories/{self.repo_id}/sync", headers=self.owner_headers,
                                  params={"branch": "main", "limit": 50})
        self.assertEqual(synced.status_code, 200, synced.text)
        roles = self.client.get(f"/projects/{self.project_id}/roles", headers=self.owner_headers).json()
        self.member_role = {role["name"]: role["id"] for role in roles}["Member"]

    def tearDown(self):
        self.client.close()
        for item in self.patches:
            item.stop()
        self.app.state.engine.dispose()
        self.tmp.cleanup()

    def register(self, email, name):
        response = self.client.post("/auth/register", json={"email": email, "name": name,
                                                            "password": "very-long-test-password"})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["user"], {"Authorization": "Bearer " + response.json()["token"]}

    def link(self, name):
        response = self.client.post(f"/projects/{self.project_id}/repositories", headers=self.owner_headers,
                                    json={"github_owner": "team", "github_name": name})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def member(self, email, name):
        """A registered person added to the workspace with the Member role."""
        user, headers = self.register(email, name)
        added = self.client.post(f"/projects/{self.project_id}/people", headers=self.owner_headers,
                                 json={"email": email, "role_id": self.member_role})
        self.assertEqual(added.status_code, 201, added.text)
        return user, headers

    def chat(self, message, headers=None, expect=200, **extra):
        reply = self.client.post(f"/repositories/{self.repo_id}/chat", headers=headers or self.owner_headers,
                                 json={"branch": "main", "message": message, **extra})
        self.assertEqual(reply.status_code, expect, reply.text)
        return reply.json()

    def listed(self, headers=None, repo_id=None, **params):
        reply = self.client.get(f"/repositories/{repo_id or self.repo_id}/questions", headers=headers or self.owner_headers,
                                params={"branch": "main", **params})
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()["questions"]

    def rows(self):
        with self.app.state.session_factory() as db:
            return db.scalars(select(QuestionLog).order_by(QuestionLog.created_at)).all()


class QuestionLogTest(QuestionBase):
    def test_a_chat_returns_a_question_id_and_a_full_trace(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            answer = self.chat("How does detectFaces work?", depth="medium")
        self.assertEqual(len(answer["question_id"]), 36)
        trace = answer["trace"]
        self.assertEqual(set(trace), TRACE_KEYS)
        self.assertEqual(trace["coverage"], answer["coverage"])
        self.assertEqual(answer["retrieval"]["coverage"], answer["coverage"])
        self.assertEqual(set(answer["coverage"]), COVERAGE_KEYS)
        self.assertEqual((trace["intent"], trace["routed"], trace["depth"], trace["scope"]), ("explain", "ai", "medium", []))
        self.assertEqual((trace["provider"], trace["local"], trace["llm_status"], trace["llm_calls"], trace["cached"]),
                         ("groq", False, "ok", 1, False))
        self.assertEqual(trace["citations"], {"valid": 1, "removed": 0, "uncited": False})
        self.assertGreater(trace["tokens"], 0)
        self.assertEqual(trace["scope_files"], 3)
        self.assertGreater(trace["candidates"], 0)
        self.assertGreater(trace["windows"], 0)
        self.assertGreater(trace["evidence_chars"], 0)
        self.assertGreater(trace["top_score"], 0)
        self.assertEqual((trace["expansion"], trace["hint_used"], trace["rerank_attempted"], trace["intent_model"]),
                         ([], False, False, None))
        self.assertIsInstance(trace["duration_ms"], int)

    def test_missing_counts_are_zero_and_never_absent(self):
        """No key: no provider, no tokens, no citation check. The trace still has every key."""
        reply = QuestionBaseNoKey.run_once(self)
        trace = reply["trace"]
        self.assertEqual(set(trace), TRACE_KEYS)
        self.assertEqual((trace["provider"], trace["tokens"], trace["llm_calls"], trace["llm_status"]),
                         (None, 0, 0, "not_configured"))
        self.assertEqual(trace["citations"], {"valid": 0, "removed": 0, "uncited": False})

    def test_the_list_returns_the_exact_shape_newest_first(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            first = self.chat("How does detectFaces work?")
            second = self.chat("Where is drawBoxes implemented?", depth="low")
        with self.app.state.session_factory() as db:  # make the order certain whatever the clock does
            older = db.get(QuestionLog, first["question_id"])
            older.created_at = older.created_at.replace(year=2020)
            db.commit()
        questions = self.listed()
        self.assertEqual([q["id"] for q in questions], [second["question_id"], first["question_id"]])
        self.assertEqual(set(questions[0]), LISTED_KEYS)
        self.assertEqual({k: questions[1][k] for k in ("question", "branch", "depth", "scope", "intent", "routed",
                                                       "llm_status", "provider", "cached", "rating")},
                         {"question": "How does detectFaces work?", "branch": "main", "depth": "medium", "scope": [],
                          "intent": "explain", "routed": "ai", "llm_status": "ok", "provider": "groq",
                          "cached": False, "rating": None})
        self.assertRegex(questions[0]["created_at"], r"^\d{4}-\d\d-\d\dT.*(\+00:00|Z)$")
        self.assertEqual(len(self.listed(limit=1)), 1)
        for bad in (0, 51):
            self.assertEqual(self.client.get(f"/repositories/{self.repo_id}/questions", headers=self.owner_headers,
                                             params={"branch": "main", "limit": bad}).status_code, 422)
        self.assertEqual(self.client.get(f"/repositories/{self.repo_id}/questions", headers=self.owner_headers,
                                         params={"branch": "../x"}).status_code, 422)

    def test_a_list_is_per_branch_and_a_scope_is_kept(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            self.chat("How does detectFaces work?", scope=["src"])
        self.assertEqual(self.listed()[0]["scope"], ["src"])
        other = self.client.get(f"/repositories/{self.repo_id}/questions", headers=self.owner_headers,
                                params={"branch": "dev"})
        self.assertEqual(other.json(), {"questions": []})

    def test_rating_can_be_set_read_back_cleared_and_changed(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            qid = self.chat("How does detectFaces work?")["question_id"]
        url = f"/questions/{qid}/rating"
        up = self.client.put(url, headers=self.owner_headers, json={"rating": 1})
        self.assertEqual((up.status_code, up.json()), (200, {"id": qid, "rating": 1}))
        self.assertEqual(self.listed()[0]["rating"], 1)
        down = self.client.put(url, headers=self.owner_headers, json={"rating": -1})
        self.assertEqual(down.json(), {"id": qid, "rating": -1})
        cleared = self.client.put(url, headers=self.owner_headers, json={"rating": 0})
        self.assertEqual(cleared.json(), {"id": qid, "rating": None})
        self.assertIsNone(self.listed()[0]["rating"])
        self.assertEqual(self.client.put(url, headers=self.owner_headers, json={"rating": 2}).status_code, 422)
        self.assertEqual(self.client.put(url, headers=self.owner_headers, json={}).status_code, 422)

    def test_delete_removes_the_row_and_a_second_delete_is_404(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            qid = self.chat("How does detectFaces work?")["question_id"]
        gone = self.client.delete(f"/questions/{qid}", headers=self.owner_headers)
        self.assertEqual((gone.status_code, gone.content), (204, b""))
        self.assertEqual(self.listed(), [])
        again = self.client.delete(f"/questions/{qid}", headers=self.owner_headers)
        self.assertEqual((again.status_code, again.json()["detail"]), (404, "Question not found"))
        self.assertEqual(self.client.put(f"/questions/{qid}/rating", headers=self.owner_headers,
                                         json={"rating": 1}).status_code, 404)

    def test_asking_the_same_question_twice_records_a_cache_row(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()) as post:
            first = self.chat("How does detectFaces work?")
            second = self.chat("How does detectFaces work?")
        self.assertEqual(post.call_count, 1)
        self.assertTrue(second["cached"])
        self.assertNotEqual(first["question_id"], second["question_id"])
        self.assertEqual(second["trace"]["routed"], "cache")
        self.assertTrue(second["trace"]["cached"])
        self.assertEqual((second["trace"]["tokens"], second["trace"]["llm_calls"]), (0, 0))
        self.assertEqual(set(second["trace"]), TRACE_KEYS)
        self.assertEqual(second["trace"]["scope_files"], first["trace"]["scope_files"])
        self.assertEqual(second["trace"]["coverage"], second["coverage"])
        by_id = {q["id"]: q for q in self.listed()}
        self.assertEqual((by_id[first["question_id"]]["routed"], by_id[first["question_id"]]["cached"]), ("ai", False))
        self.assertEqual((by_id[second["question_id"]]["routed"], by_id[second["question_id"]]["cached"]), ("cache", True))
        self.assertEqual(second["answer"], first["answer"])

    def test_a_chat_writes_no_memory_chat_audit_row(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            self.chat("How does detectFaces work?")
            self.chat("How does detectFaces work?")  # the cache path
            self.chat("Where is drawBoxes implemented?", depth="low")  # the direct path
        with self.app.state.session_factory() as db:
            actions = {row.action for row in db.scalars(select(AuditEvent))}
        self.assertNotIn("memory.chat", actions)

    def test_nothing_indexed_is_logged_as_none_with_a_trace_and_coverage(self):
        beta = self.link("beta")  # linked, never synced
        reply = self.client.post(f"/repositories/{beta}/chat", headers=self.owner_headers,
                                 json={"branch": "main", "message": "How does detectFaces work?"})
        self.assertEqual(reply.status_code, 200, reply.text)
        answer = reply.json()
        self.assertEqual((answer["llm_status"], answer["index_state"]), ("no_safe_evidence", "not_synced"))
        self.assertEqual(len(answer["question_id"]), 36)
        self.assertEqual(set(answer["trace"]), TRACE_KEYS)
        self.assertEqual(answer["trace"]["routed"], "none")
        self.assertEqual(answer["coverage"], {"indexed_files": None, "eligible_files": None, "file_cap": None,
                                              "partial": False, "reasons": [], "known": False})
        self.assertEqual(self.listed(repo_id=beta)[0]["routed"], "none")

    def test_a_file_outside_the_snapshot_still_gets_an_id_a_trace_and_coverage(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            reply = self.client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                     json={"branch": "main", "path": "docs/new.md", "message": "What is in this file?"})
        self.assertEqual(reply.status_code, 200, reply.text)
        answer = reply.json()
        self.assertEqual(answer["tool_used"], "inspect_file")
        self.assertEqual(len(answer["question_id"]), 36)
        self.assertEqual(set(answer["trace"]), TRACE_KEYS)
        self.assertIn(answer["trace"]["routed"], {"ai", "none"})
        self.assertEqual(answer["trace"]["routed"], "ai" if answer["llm_status"] == "ok" else "none")
        self.assertEqual(set(answer["coverage"]), COVERAGE_KEYS)

    def test_a_very_high_question_is_refused_and_leaves_no_question_behind(self):
        # A finished Deepest run is logged like any question: test_explain_runs.QuestionLogTest.
        with patch("app.providers.httpx.post", return_value=groq_reply()) as post:
            refused = self.client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                       json={"branch": "main", "message": "How does detectFaces work?", "depth": "very_high"})
        self.assertEqual(refused.status_code, 422, refused.text)
        self.assertIn("explain-runs", refused.json()["detail"])
        post.assert_not_called()
        self.assertEqual(self.listed(), [])


class QuestionBaseNoKey(QuestionBase):
    options: dict = {}

    @staticmethod
    def run_once(case):
        """Ask one question on an app with no provider key (the same database, a second app on top of it)."""
        keyless = create_app(Settings(case.db_url, SECRET))
        try:
            with TestClient(keyless) as client:
                reply = client.post(f"/repositories/{case.repo_id}/chat", headers=case.owner_headers,
                                    json={"branch": "main", "message": "How does detectFaces work?"})
            assert reply.status_code == 200, reply.text
            return reply.json()
        finally:
            keyless.state.engine.dispose()


class PartialIndexTest(QuestionBase):
    options = {**QuestionBase.options, "max_index_files": 1}

    def test_a_show_answer_on_a_partial_index_says_how_much_it_covers(self):
        self.assertEqual(self.client.get(f"/repositories/{self.repo_id}/sync-status", headers=self.owner_headers,
                                         params={"branch": "main"}).json()["coverage"]["eligible_files"], 3)
        with patch("app.providers.httpx.post") as post:
            answer = self.chat("Where is detectFaces implemented?", depth="low")
        post.assert_not_called()
        self.assertEqual(answer["retrieval"]["routed"], "show")
        self.assertEqual(answer["trace"]["routed"], "show")
        self.assertEqual(answer["trace"]["intent"], "show")
        self.assertIn("covers 1 of 3 files", answer["answer"])
        self.assertTrue(answer["coverage"]["partial"])
        self.assertEqual(answer["trace"]["coverage"], answer["coverage"])
        self.assertEqual(self.listed()[0]["routed"], "show")

    def test_the_summary_fallback_says_it_too_and_a_model_answer_is_left_alone(self):
        keyless = create_app(Settings(self.db_url, SECRET, max_index_files=1))
        try:
            with TestClient(keyless) as client:
                fallback = client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                       json={"branch": "main", "message": "How does detectFaces work?"}).json()
        finally:
            keyless.state.engine.dispose()
        self.assertEqual(fallback["llm_status"], "not_configured")
        self.assertIn("covers 1 of 3 files", fallback["answer"])
        with patch("app.providers.httpx.post", return_value=groq_reply()) as post:
            modelled = self.chat("Explain how detectFaces works step by step")
        self.assertEqual(modelled["llm_status"], "ok")
        self.assertNotIn("covers 1 of 3 files", modelled["answer"])  # the model was told in its prompt instead
        self.assertIn("1 of 3 files", json.dumps(post.call_args.kwargs["json"]))


class CompleteIndexTest(QuestionBase):
    def test_a_complete_index_adds_no_note_to_a_direct_answer(self):
        answer = self.chat("Where is detectFaces implemented?", depth="low")
        self.assertEqual(answer["trace"]["routed"], "show")
        self.assertFalse(answer["coverage"]["partial"])
        self.assertNotIn("This index covers", answer["answer"])


class PrivacyTest(QuestionBase):
    def setUp(self):
        super().setUp()
        self.alice, self.alice_headers = self.member("alice@example.com", "Alice")
        self.bob, self.bob_headers = self.member("bob@example.com", "Bob")
        self.outsider, self.outsider_headers = self.register("outsider@example.com", "Outsider")

    def test_one_member_never_sees_anothers_questions(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            mine = self.chat("How does detectFaces work?", headers=self.alice_headers)
        self.assertEqual([q["id"] for q in self.listed(headers=self.alice_headers)], [mine["question_id"]])
        self.assertEqual(self.listed(headers=self.bob_headers), [])
        self.assertEqual(self.listed(headers=self.owner_headers), [])  # not even the workspace owner

    def test_an_outsider_gets_404_for_the_list_the_rating_and_the_delete(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            qid = self.chat("How does detectFaces work?", headers=self.alice_headers)["question_id"]
        listing = self.client.get(f"/repositories/{self.repo_id}/questions", headers=self.outsider_headers,
                                  params={"branch": "main"})
        self.assertEqual((listing.status_code, listing.json()["detail"]), (404, "Repository not found"))
        rated = self.client.put(f"/questions/{qid}/rating", headers=self.outsider_headers, json={"rating": -1})
        self.assertEqual((rated.status_code, rated.json()["detail"]), (404, "Question not found"))
        deleted = self.client.delete(f"/questions/{qid}", headers=self.outsider_headers)
        self.assertEqual((deleted.status_code, deleted.json()["detail"]), (404, "Question not found"))
        self.assertEqual(self.chat("How does detectFaces work?", headers=self.outsider_headers, expect=404)["detail"],
                         "Repository not found")
        # A wrong id and someone else's id look the same.
        missing = self.client.delete("/questions/00000000-0000-0000-0000-000000000000", headers=self.alice_headers)
        self.assertEqual((missing.status_code, missing.json()), (404, rated.json()))
        self.assertEqual(self.listed(headers=self.alice_headers)[0]["rating"], None)

    def test_another_member_cannot_rate_or_delete_and_the_row_is_unchanged(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            qid = self.chat("How does detectFaces work?", headers=self.alice_headers)["question_id"]
        self.client.put(f"/questions/{qid}/rating", headers=self.alice_headers, json={"rating": 1})
        for headers in (self.bob_headers, self.owner_headers):  # the owner of the workspace is "another person" too
            rated = self.client.put(f"/questions/{qid}/rating", headers=headers, json={"rating": -1})
            self.assertEqual((rated.status_code, rated.json()["detail"]), (404, "Question not found"))
            cleared = self.client.put(f"/questions/{qid}/rating", headers=headers, json={"rating": 0})
            self.assertEqual(cleared.status_code, 404)
            deleted = self.client.delete(f"/questions/{qid}", headers=headers)
            self.assertEqual((deleted.status_code, deleted.json()["detail"]), (404, "Question not found"))
        kept = self.listed(headers=self.alice_headers)
        self.assertEqual([(q["id"], q["rating"]) for q in kept], [(qid, 1)])

    def test_every_question_route_needs_a_sign_in(self):
        self.assertEqual(self.client.get(f"/repositories/{self.repo_id}/questions", params={"branch": "main"}).status_code, 401)
        self.assertEqual(self.client.put("/questions/x/rating", json={"rating": 1}).status_code, 401)
        self.assertEqual(self.client.delete("/questions/x").status_code, 401)

    def test_the_same_question_by_two_members_gives_each_their_own_row_and_cache_never_leaks_an_id(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()) as post:
            first = self.chat("How does detectFaces work?", headers=self.alice_headers)
            second = self.chat("How does detectFaces work?", headers=self.bob_headers)
        self.assertEqual(post.call_count, 1)  # same rights, same commit: Bob is served the saved answer
        self.assertTrue(second["cached"])
        self.assertNotEqual(second["question_id"], first["question_id"])  # a fresh row for Bob, never Alice's id
        self.assertEqual([q["id"] for q in self.listed(headers=self.alice_headers)], [first["question_id"]])
        self.assertEqual([q["id"] for q in self.listed(headers=self.bob_headers)], [second["question_id"]])
        self.assertEqual(self.listed(headers=self.bob_headers)[0]["routed"], "cache")
        with self.app.state.session_factory() as db:
            by_id = {row.id: row.user_id for row in db.scalars(select(QuestionLog))}
        self.assertEqual(by_id, {first["question_id"]: self.alice["id"], second["question_id"]: self.bob["id"]})
        with self.app.state.session_factory() as db:  # the saved answer itself carries no question id
            from app.models import AnswerCache
            for cached in db.scalars(select(AnswerCache)):
                self.assertNotIn("question_id", json.loads(cached.payload))

    def test_deleting_my_question_leaves_the_other_members_rows(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            mine = self.chat("How does detectFaces work?", headers=self.alice_headers)["question_id"]
            theirs = self.chat("Where is drawBoxes implemented?", headers=self.bob_headers, depth="low")["question_id"]
        self.assertEqual(self.client.delete(f"/questions/{mine}", headers=self.alice_headers).status_code, 204)
        self.assertEqual([q["id"] for q in self.listed(headers=self.bob_headers)], [theirs])

    def test_the_log_keeps_no_answer_no_code_no_key_and_the_log_line_no_question_text(self):
        question = "How does detectFaces work? my-private-wording"
        with patch("app.providers.httpx.post", return_value=groq_reply()), \
                self.assertLogs("devhive.ask", level="INFO") as captured:
            answer = self.chat(question, headers=self.alice_headers)
        self.assertIn(MARKER, answer["answer"])
        with self.app.state.session_factory() as db:
            row = db.get(QuestionLog, answer["question_id"])
            everything = json.dumps({column.name: str(getattr(row, column.name)) for column in QuestionLog.__table__.columns})
        self.assertEqual(row.question, question)
        for secret in (MARKER, "cascade work", "rectangle(frame", "int detectFaces(Mat frame", GROQ_KEY, "gsk_",
                       "owner-github-token", "very-long-test-password", answer["answer"]):
            self.assertNotIn(secret, everything, secret)
        # The list never carries the trace or any answer text either.
        self.assertNotIn(MARKER, json.dumps(self.listed(headers=self.alice_headers)))
        self.assertNotIn("trace", self.listed(headers=self.alice_headers)[0])
        # One structured line, with ids and numbers and never the question.
        lines = [r.getMessage() for r in captured.records if r.getMessage().startswith("question ")]
        self.assertEqual(len(lines), 1)
        self.assertNotIn("my-private-wording", lines[0])
        self.assertNotIn("detectFaces", lines[0])
        fields = json.loads(lines[0].removeprefix("question "))
        self.assertEqual(set(fields), {"id", "repo", "branch", "depth", "intent", "routed", "windows", "candidates",
                                       "provider", "status", "tokens", "cached", "ms", "chars"})
        self.assertEqual((fields["id"], fields["chars"], fields["routed"], fields["status"], fields["cached"]),
                         (answer["question_id"], len(question), "ai", "ok", False))

    def test_a_deleted_question_leaves_nothing_in_the_log_table(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            qid = self.chat("How does detectFaces work?", headers=self.alice_headers)["question_id"]
        self.client.delete(f"/questions/{qid}", headers=self.alice_headers)
        self.assertEqual(self.rows(), [])


class BusyDatabaseTest(QuestionBase):
    def test_commit_or_skip_rolls_back_and_says_no_when_the_database_is_busy(self):
        session = MagicMock()
        session.commit.side_effect = OperationalError("x", {}, Exception())
        with self.assertLogs("devhive.ask", level="WARNING") as captured:
            self.assertFalse(commit_or_skip(session, "question log"))
        session.rollback.assert_called_once()
        self.assertIn("Database busy: question log not saved", captured.output[0])
        fine = MagicMock()
        self.assertTrue(commit_or_skip(fine, "question log"))
        fine.rollback.assert_not_called()

    def test_an_answer_is_returned_when_the_commit_of_the_side_records_fails(self):
        real = Session.commit

        def busy(session):
            if any(isinstance(item, QuestionLog) for item in session.new):
                raise OperationalError("COMMIT", {}, Exception("database is locked"))
            return real(session)

        with patch("app.providers.httpx.post", return_value=groq_reply()), patch.object(Session, "commit", busy), \
                self.assertLogs("devhive.ask", level="WARNING") as captured:
            answer = self.chat("How does detectFaces work?")
        self.assertEqual(answer["llm_status"], "ok")
        self.assertIn(MARKER, answer["answer"])
        self.assertIsNone(answer["question_id"])
        self.assertEqual(set(answer["trace"]), TRACE_KEYS)  # the trace is built before anything is saved
        self.assertTrue(any("Database busy" in line for line in captured.output))
        self.assertEqual(self.listed(), [])  # nothing half-saved
        self.assertEqual(self.rows(), [])
        # Once the database is free again the next question is saved normally.
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            later = self.chat("Where is drawBoxes implemented?", depth="low")
        self.assertEqual(len(later["question_id"]), 36)
        self.assertEqual(len(self.listed()), 1)

    def test_an_answer_is_returned_when_saving_the_cache_entry_is_what_fails(self):
        busy = OperationalError("DELETE", {}, Exception("database is locked"))
        with patch("app.providers.httpx.post", return_value=groq_reply()), \
                patch("app.routes.memory.answer_cache.store", side_effect=busy), \
                self.assertLogs("devhive.ask", level="WARNING"):
            answer = self.chat("How does detectFaces work?")
        self.assertEqual((answer["llm_status"], answer["question_id"]), ("ok", None))
        self.assertIn(MARKER, answer["answer"])
        self.assertEqual(self.rows(), [])

    def test_a_cache_hit_is_also_returned_when_its_log_row_cannot_be_saved(self):
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            self.chat("How does detectFaces work?")
        real = Session.commit

        def busy(session):
            if any(isinstance(item, QuestionLog) for item in session.new):
                raise OperationalError("COMMIT", {}, Exception("database is locked"))
            return real(session)

        with patch.object(Session, "commit", busy), self.assertLogs("devhive.ask", level="WARNING"):
            again = self.chat("How does detectFaces work?")
        self.assertTrue(again["cached"])
        self.assertIsNone(again["question_id"])
        self.assertEqual(len(self.rows()), 1)


if __name__ == "__main__":
    unittest.main()
