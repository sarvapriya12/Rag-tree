import os
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from sqlalchemy import select
from app import providers
from app.answers import history_answer, show_answer
from app.config import Settings
from app.models import BranchEmbeddingState
from app.query import INTENTS, classify, skips_ai, understand
from app.rag import _vector_id
from app.rerank import rerank
from app.retrieval import FOCUS_FOLDERS, focus_folders
from app.routes.memory import scoped_history
import test_providers as prov
from test_retrieval import file_chunk

SECRET = prov.SECRET


RULES_FILE = Path(__file__).parent / "data" / "intent_rules.tsv"


def rule_rows():
    """(question, intent) for every data row of intent_rules.tsv; the header, blank lines and # lines are skipped."""
    rows = []
    for line in RULES_FILE.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#") or line.startswith("question\t"):
            continue
        question, intent = line.split("\t")
        rows.append((question, intent))
    return rows


class ClassifyTest(unittest.TestCase):
    def test_every_row_of_the_rule_file_gets_its_intent(self):
        rows = rule_rows()
        self.assertGreaterEqual(len(rows), 17)
        for question, intent in rows:
            self.assertEqual(classify(question), intent, question)

    def test_the_rule_file_has_a_row_for_each_intent_and_only_known_intents(self):
        self.assertEqual({intent for _, intent in rule_rows()}, set(INTENTS))

    def test_flow_is_not_an_intent(self):
        self.assertNotIn("flow", INTENTS)
        for question in ("Trace the request flow from the API to the database", "What is the end-to-end pipeline?"):
            self.assertNotEqual(classify(question), "flow", question)
            self.assertEqual(understand(question).intent, "explain", question)

    def test_who_calls_and_when_does_are_questions_for_the_model_not_commit_lists(self):
        for question in ("When does the weekly sync run?", "Who calls parseConfig?"):
            intent = classify(question)
            self.assertFalse(skips_ai(intent, "low"), question)
            self.assertFalse(skips_ai(intent, "medium"), question)
        self.assertTrue(skips_ai(classify("Who wrote detectFaces?"), "low"))

    def test_only_show_and_history_skip_the_model_and_only_at_low_and_medium(self):
        for depth in ("low", "medium"):
            self.assertTrue(skips_ai("show", depth))
            self.assertTrue(skips_ai("history", depth))
            self.assertFalse(skips_ai("explain", depth))
            self.assertFalse(skips_ai("overview", depth))
        for depth in ("high", "very_high"):
            self.assertFalse(skips_ai("show", depth))
            self.assertFalse(skips_ai("history", depth))


class UnderstandTest(unittest.TestCase):
    def test_a_question_with_nothing_specific_describes_the_scope(self):
        for question in ("tell me about this", "explain me its code", "what is this"):
            found = understand(question)
            self.assertTrue(found.vague, question)
            self.assertEqual(found.intent, "overview", question)

    def test_specific_names_are_not_vague(self):
        for question in ("explain detectFaces", "what does parse_config do", "show cartoon.cpp"):
            self.assertFalse(understand(question).vague, question)

    def test_a_follow_up_borrows_the_files_of_the_previous_answer(self):
        found = understand("show me the code snippet", ["Chapter1/cartoon.cpp", "Chapter1/skin.cpp"])
        self.assertTrue(found.followup)
        self.assertFalse(found.vague)
        self.assertEqual(found.intent, "show")
        self.assertIn("cartoon", found.search_text)
        self.assertIn("skin", found.search_text)
        self.assertEqual(found.search_text.split(" ", 1)[0], "show")
        alone = understand("show me the code snippet")
        self.assertTrue(alone.vague)  # nothing to refer to
        self.assertEqual(alone.search_text, "show me the code snippet")

    def test_a_question_that_names_something_is_not_a_follow_up(self):
        found = understand("how does it use detectFaces", ["a/b.cpp"])
        self.assertFalse(found.followup)
        self.assertNotIn("b", found.search_text.split()[-1])


class FocusTest(unittest.TestCase):
    def folders(self, count, weak_from=None):
        chunks = [file_chunk(i + 1, f"Chapter{i + 1}/a.cpp", 1, 25, f"fn{i}") for i in range(count)]
        scores = {_vector_id(c): 1.0 - i * 0.05 for i, c in enumerate(chunks)}
        if weak_from is not None:
            for chunk in chunks[weak_from:]:
                scores[_vector_id(chunk)] = 0.1
        relevance = {c.path.split("/")[0]: scores[_vector_id(c)] for c in chunks}
        return chunks, relevance

    def test_a_pointed_question_reads_at_most_a_few_folders(self):
        ranked, relevance = self.folders(9)
        chosen = focus_folders(ranked, relevance, [])
        self.assertEqual(len(chosen), FOCUS_FOLDERS)
        self.assertEqual(chosen, {"Chapter1", "Chapter2", "Chapter3"})

    def test_a_folder_far_below_the_best_is_left_out(self):
        ranked, relevance = self.folders(4, weak_from=1)
        self.assertEqual(focus_folders(ranked, relevance, []), {"Chapter1"})

    def test_only_the_top_hits_count_even_when_every_folder_scores_alike(self):
        ranked, relevance = self.folders(9)
        relevance = {name: 0.9 for name in relevance}  # a common word: every folder "matches"
        self.assertLessEqual(len(focus_folders(ranked, relevance, [])), FOCUS_FOLDERS)

    def test_nothing_matched_means_no_folders(self):
        ranked, relevance = self.folders(3)
        self.assertEqual(focus_folders(ranked, {name: 0.0 for name in relevance}, []), set())
        self.assertEqual(focus_folders([], {}, []), set())


class FakeCrossEncoder:
    def __init__(self, favourite):
        self.favourite = favourite

    def predict(self, pairs):
        return [1.0 if self.favourite in text else 0.0 for _, text in pairs]


class RerankTest(unittest.TestCase):
    def setUp(self):
        self.settings = Settings("sqlite://", SECRET, rerank_top=3)
        self.chunks = [file_chunk(i + 1, f"src/f{i}.py", 1, 5, f"fn{i}", body=f"def fn{i}(): pass") for i in range(5)]
        self.scores = {_vector_id(c): 1.0 - i * 0.1 for i, c in enumerate(self.chunks)}

    def test_the_cross_encoder_can_promote_a_better_answer_within_the_top(self):
        ranked = rerank("where is fn2", self.chunks, self.scores, self.settings, model=FakeCrossEncoder("fn2"))
        self.assertEqual(ranked[0].symbol, "fn2")  # promoted from third
        self.assertEqual(ranked[1].symbol, "fn0")  # the search rank still counts
        self.assertEqual([c.symbol for c in ranked[3:]], ["fn3", "fn4"])  # below the cut: unchanged order
        self.assertEqual(self.scores[_vector_id(ranked[0])], 1.0)

    def test_the_tail_never_outscores_the_reranked_head(self):
        ranked = rerank("fn2", self.chunks, self.scores, self.settings, model=FakeCrossEncoder("fn2"))
        head = min(self.scores[_vector_id(c)] for c in ranked[:3])
        self.assertTrue(all(self.scores[_vector_id(c)] < head for c in ranked[3:]))

    def test_without_a_model_or_when_it_fails_the_order_is_kept(self):
        self.assertEqual(rerank("q", self.chunks, self.scores, self.settings), self.chunks)

        class Broken:
            def predict(self, pairs):
                raise RuntimeError("model crashed")

        self.assertEqual(rerank("q", self.chunks, self.scores, self.settings, model=Broken()), self.chunks)

    def test_a_model_that_cannot_be_loaded_is_skipped_once(self):
        settings = Settings("sqlite://", SECRET, rerank_model="no/such-model")
        from app import rerank as module
        module._FAILED.discard("no/such-model")
        with patch.object(module, "_load", side_effect=OSError("offline")) as load:
            self.assertIsNone(module.get_model(settings))
            self.assertIsNone(module.get_model(settings))
        self.assertEqual(load.call_count, 1)


class AnswersTest(unittest.TestCase):
    def test_show_answer_quotes_the_code_in_a_fence_with_its_location(self):
        rows = [{"path": "src/a.py", "symbol": "run", "start_line": 3, "end_line": 5, "score": 0.5,
                 "code": "def run():\n    return 1", "github_url": "https://github.com/o/r/blob/x/src/a.py#L3-L5"},
                {"path": "src/b.py", "score": 0.9, "code": "x = 1", "start_line": 1, "end_line": 1}]
        text = show_answer("main", rows)
        self.assertTrue(text.startswith("Closest matches on `main`:"))
        self.assertLess(text.index("src/b.py"), text.index("src/a.py"))  # best first
        self.assertIn("```python\ndef run():\n    return 1\n```", text)
        self.assertIn("lines 3-5", text)
        self.assertIn("[GitHub](https://github.com/o/r/blob/x/src/a.py#L3-L5)", text)
        self.assertEqual(show_answer("main", []), "")

    def test_code_that_contains_a_fence_does_not_break_out_of_it(self):
        text = show_answer("main", [{"path": "README.md", "code": "```sh\nrun\n```", "score": 1.0}])
        self.assertIn("````markdown", text)

    def test_history_answer_lists_commits_and_people(self):
        row = {"path": "src/a.py", "symbol": "run", "start_line": 1, "end_line": 9, "score": 1.0,
               "history": [{"sha": "a" * 40, "message": "Fix the bug\n\nlong body", "author": "Alice",
                            "committed_at": "2026-02-01T00:00:00Z", "additions": 3, "deletions": 1}],
               "contributors": [{"person": "Alice", "commits": 2}]}
        team = [{"person": "Alice", "commits": 2, "first_at": "2026-01-01T00:00:00Z", "last_at": "2026-02-01T00:00:00Z"}]
        text = history_answer("main", [row], team)
        self.assertIn("`aaaaaaa` Fix the bug — Alice, 2026-02-01 (+3/-1)", text)
        self.assertNotIn("long body", text)
        self.assertIn("**Contributors to this file:** Alice (2)", text)
        self.assertIn("Alice — 2 commits (2026-01-01 to 2026-02-01)", text)
        self.assertEqual(history_answer("main", [{"path": "a", "history": []}], None), "")


class BroadWordsTest(unittest.TestCase):
    def test_a_singular_container_word_does_not_make_a_question_an_overview(self):
        from app.retrieval import is_broad
        self.assertFalse(is_broad("Which file detects markers in the iPhone AR chapter?", [], "medium"))
        self.assertFalse(is_broad("What does this module do?", [], "medium"))
        self.assertTrue(is_broad("What do the chapters do?", [], "medium"))
        self.assertTrue(is_broad("What does each chapter do?", [], "medium"))
        self.assertEqual(classify("Which file detects markers in the iPhone AR chapter?"), "show")


class FocusedSummaryTest(unittest.TestCase):
    def test_a_pointed_summary_lists_only_folders_with_matching_code(self):
        from app.routes.memory import extractive_answer
        rows = [{"path": "Chapter1/a.cpp", "symbol": "run", "start_line": 1, "end_line": 9, "group": "Chapter1",
                 "history": [], "contributors": [], "imports": [], "used_by": []},
                {"path": "Chapter1/b.cpp", "symbol": "stop", "start_line": 1, "end_line": 9, "group": "Chapter1",
                 "history": [], "contributors": [], "imports": [], "used_by": []}]
        outline = {"folders": [{"path": f"Chapter{i}", "files": 3, "symbols": []} for i in range(1, 11)]}
        pointed = extractive_answer("main", rows, None, "", outline, focused=True)
        self.assertNotIn("summary only", pointed)
        self.assertNotIn("**Coverage:**", pointed)
        self.assertIn("`Chapter1`", pointed)
        overview = extractive_answer("main", rows, None, "", outline, focused=False)
        self.assertIn("summary only", overview)
        self.assertIn("**Coverage:** 10 of 10", overview)


class FakeCommit:
    def __init__(self, name):
        self.name = name


class ScopedHistoryTest(unittest.TestCase):
    def test_history_is_limited_to_commits_that_touched_the_scope(self):
        inside, outside = FakeCommit("c1"), FakeCommit("c2")
        history = ([(inside, [{"name": "Chapter1/a.cpp"}]), (outside, [{"name": "Chapter6/b.cpp"}, {"name": "README.md"}])], {}, {})
        kept = scoped_history(history, ["Chapter1"])[0]
        self.assertEqual([commit.name for commit, _ in kept], ["c1"])
        self.assertEqual(len(scoped_history(history, [])[0]), 2)  # no scope: everything


class RoutedChatTest(prov.KeyedBase):
    def post_recorder(self, text="It detects faces [S1].", fast_status=200):
        sent = []

        def post(url, **kwargs):
            sent.append(kwargs["json"])
            if kwargs["json"]["model"] == "llama-3.1-8b-instant" and fast_status != 200:
                return httpx.Response(fast_status, request=httpx.Request("POST", url))
            return prov.reply(text)

        return post, sent

    def test_a_show_question_is_answered_from_the_index_without_the_model(self):
        with self.keyed() as client, patch("app.providers.httpx.post") as post:
            answer = self.ask(client, "Where is detectFaces implemented?", "medium")
        post.assert_not_called()
        self.assertEqual((answer["llm_status"], answer["tool_used"]), ("not_needed", "code_lookup"))
        self.assertEqual((answer["retrieval"]["routed"], answer["retrieval"]["llm_calls"]), ("show", 0))
        self.assertIn("```cpp", answer["answer"])
        self.assertIn("`detectFaces`", answer["answer"])
        # The excerpt opens at the definition, with its doc comment, not halfway through the function.
        self.assertIn("// Detects faces in a frame using a Haar cascade.\nint detectFaces(Mat frame, Mat gray)", answer["answer"])

    def test_the_same_question_at_high_depth_does_use_the_model(self):
        with self.keyed() as client, patch("app.providers.httpx.post", return_value=prov.reply()) as post:
            answer = self.ask(client, "Where is detectFaces implemented?", "high")
        self.assertEqual(answer["llm_status"], "ok")
        self.assertGreaterEqual(post.call_count, 1)

    def test_a_who_and_when_question_lists_the_commits_without_the_model(self):
        with self.keyed() as client, patch("app.providers.httpx.post") as post:
            answer = self.ask(client, "Who changed detectFaces and when?", "low")
        post.assert_not_called()
        self.assertEqual(answer["retrieval"]["routed"], "history")
        self.assertIn("Speed up face detection", answer["answer"])
        self.assertIn("Alice", answer["answer"])

    def test_a_follow_up_uses_the_previous_files_and_no_model(self):
        with self.keyed() as client, patch("app.providers.httpx.post") as post:
            reply = client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                json={"branch": "main", "message": "show me its code", "depth": "low",
                                      "context": ["src/detect.cpp", "../../etc/passwd"]})
        self.assertEqual(reply.status_code, 200, reply.text)
        answer = reply.json()
        post.assert_not_called()
        self.assertEqual(answer["retrieval"]["routed"], "show")
        self.assertEqual(answer["files"][0]["path"], "src/detect.cpp")

    def test_a_vague_question_describes_the_scope_instead_of_guessing(self):
        with self.keyed() as client, patch("app.providers.httpx.post", return_value=prov.reply()):
            reply = client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                json={"branch": "main", "message": "tell me about this", "depth": "low", "scope": ["src"]})
        answer = reply.json()
        self.assertEqual((answer["retrieval"]["intent"], answer["retrieval"]["focused"]), ("overview", False))
        self.assertEqual({f["path"] for f in answer["files"]} <= {"src/detect.cpp", "src/detect.h"}, True)
        self.assertTrue(answer["files"])

    def test_a_question_that_matches_nothing_falls_back_to_describing_the_scope(self):
        with self.keyed() as client, patch("app.providers.httpx.post", return_value=prov.reply()):
            reply = client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                json={"branch": "main", "message": "tell me abbout it", "depth": "low", "scope": ["src"]})
        answer = reply.json()
        self.assertTrue(answer["files"])
        self.assertFalse(answer["retrieval"]["focused"])

    def test_a_pointed_question_is_not_told_to_tour_every_folder(self):
        post, sent = self.post_recorder()
        with self.keyed() as client, patch("app.providers.httpx.post", side_effect=post):
            pointed = self.ask(client, "How does detectFaces work?", "medium")
            overview = self.ask(client, "What does each folder do?", "medium")
        self.assertTrue(pointed["retrieval"]["focused"])
        self.assertFalse(overview["retrieval"]["focused"])
        focused_call, overview_call = sent[0], sent[1]
        system, user = focused_call["messages"][0]["content"], focused_call["messages"][1]["content"]
        self.assertIn("pointed question", system)
        self.assertNotIn("Cover every folder", system)
        self.assertNotIn("Folders in scope", user)
        self.assertIn("Folders in scope", overview_call["messages"][1]["content"])

    def test_history_is_left_out_of_evidence_unless_asked_for(self):
        post, sent = self.post_recorder()
        with self.keyed() as client, patch("app.providers.httpx.post", side_effect=post):
            self.ask(client, "How does detectFaces work?", "high")
            self.ask(client, "Who changed detectFaces and when?", "high")
        answers = [call for call in sent if call["model"] != "llama-3.1-8b-instant"]
        self.assertNotIn("Contributors on branch", answers[0]["messages"][1]["content"])
        self.assertIn("Contributors on branch", answers[1]["messages"][1]["content"])

    def test_a_failing_query_rewrite_does_not_stop_the_answer(self):
        post, sent = self.post_recorder(fast_status=500)
        with self.keyed() as client, patch("app.providers.httpx.post", side_effect=post):
            answer = self.ask(client, "How does detectFaces work?", "high")
        self.assertEqual(answer["llm_status"], "ok")
        self.assertEqual(sent[0]["model"], "llama-3.1-8b-instant")

    def test_a_branch_that_was_never_synced_says_so_and_offers_sync(self):
        project = self.client.get("/projects", headers=self.owner_headers).json()[0]["id"]
        beta = self.client.post(f"/projects/{project}/repositories", headers=self.owner_headers,
                                json={"github_owner": "team", "github_name": "beta"}).json()["id"]
        reply = self.client.post(f"/repositories/{beta}/chat", headers=self.owner_headers,
                                 json={"branch": "main", "message": "How does detectFaces work?"})
        answer = reply.json()
        self.assertEqual((answer["index_state"], answer["action"]), ("not_synced", "sync"))
        self.assertIn("has not been synced", answer["answer"])

    def test_an_index_from_an_older_version_says_it_must_be_rebuilt(self):
        with self.app.state.session_factory() as db:
            state = db.execute(select(BranchEmbeddingState)).scalar_one()
            state.profile = "semantic-v1:old-model"
            db.commit()
        answer = self.ask(self.client, "How does detectFaces work?", "low")
        self.assertEqual((answer["index_state"], answer["action"]), ("outdated", "sync"))
        self.assertIn("older version", answer["answer"])

    def test_an_empty_scope_is_reported_without_a_sync_prompt(self):
        reply = self.client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                 json={"branch": "main", "message": "How does it work?", "scope": ["no/such/folder"]})
        answer = reply.json()
        self.assertEqual((answer["index_state"], answer["action"]), ("empty_scope", None))
        self.assertTrue(providers.BUCKETS)  # no provider was needed


if __name__ == "__main__":
    unittest.main()
