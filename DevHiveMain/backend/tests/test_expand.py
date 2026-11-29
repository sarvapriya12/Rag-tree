"""Symbol-table query expansion, the reranker's health and warm-up, and the two measurement scripts (WP-B09).

Expansion is code, not a model: these tests check that it only adds names that exist in the branch's symbol table or
file list, that it is bounded, that it leaves the question alone when nothing matches, and that it is off by default.
The scripts are run on a throwaway database and fakes; no real repository, model or key is used, and the timings and
rates they print here say nothing about real quality.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

import httpx
from fastapi.testclient import TestClient
from app import expand, health, local_models, providers, rag, rerank
from app.config import Settings
from app.main import create_app
from app.models import Symbol
from test_local_models import local_reply, tags
from test_questions import QuestionBase

SECRET = "testing-secret-at-least-32-characters-long"
GEMINI_KEY = "AIza" + "a1B2c3D4e5" * 3 + "xyz12"
BACKEND = Path(__file__).resolve().parents[1]
WEEK_SYMBOLS = ["claim_week", "next_run", "due_week"]


def script(name: str):
    spec = importlib.util.spec_from_file_location(name, BACKEND / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


eval_repo, measure_local = script("eval_repo"), script("measure_local")


def run_script(name: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(BACKEND / "scripts" / name), *args], cwd=BACKEND, capture_output=True,
                          text=True, timeout=120, env={**os.environ, "DEVHIVE_DATABASE_URL": "sqlite://"})


class PartsTest(unittest.TestCase):
    def test_names_are_split_into_lower_case_words(self):
        self.assertEqual(expand.parts("WeeklySyncRun"), {"weekly", "sync", "run"})
        self.assertEqual(expand.parts("claim_week"), {"claim", "week"})
        self.assertEqual(expand.parts("src/api/Store.loadAll"), {"src", "api", "store", "load", "all"})
        self.assertEqual(expand.parts("HTTPServer"), {"http", "server"})

    def test_short_parts_and_digits_are_dropped(self):
        self.assertEqual(expand.parts("a_b_cd"), set())
        self.assertEqual(expand.parts("get2x"), {"get"})

    def test_question_stems_skip_filler_and_fold_endings(self):
        self.assertEqual(expand.question_stems("Where is the week claimed?"), {"week", "claim"})
        self.assertEqual(expand.question_stems("tell me about this"), set())
        self.assertEqual(expand.question_stems("what does detectFaces do"), {"detect", "face"})

    def test_a_whole_word_scores_one_and_a_long_prefix_half(self):
        self.assertEqual(expand.score("claim_week", {"week", "claim"}), 2)
        self.assertEqual(expand.score("due_week", {"week", "claim"}), 1)
        self.assertEqual(expand.score("next_run", {"week", "claim"}), 0)
        self.assertEqual(expand.score("recognizer", {"recogni"}), 0.5)   # 7 letters: a prefix counts for half
        self.assertEqual(expand.score("recognizer", {"reco"}), 0)         # under 5 letters: no prefix credit


class ExpandBase(QuestionBase):
    options: dict = {}

    def add_symbols(self, names, path="src/schedule.py", branch="main"):
        with self.app.state.session_factory() as db:
            for name in names:
                db.add(Symbol(repository_id=self.repo_id, branch=branch, path=path, name=name, short=name.lower(),
                              kind="function", start_line=1, end_line=2))
            db.commit()

    def expanded(self, question, **extra):
        with self.app.state.session_factory() as db:
            return expand.expand(db, self.repo_id, "main", question, **extra)

    def known_names(self):
        with self.app.state.session_factory() as db:
            from sqlalchemy import select
            from app.models import FileMeta
            names = set(db.scalars(select(Symbol.name).where(Symbol.repository_id == self.repo_id)))
            paths = db.scalars(select(FileMeta.path).where(FileMeta.repository_id == self.repo_id)).all()
        return names | {path.rsplit("/", 1)[-1].rsplit(".", 1)[0] for path in paths}


class ExpandTest(ExpandBase):
    def setUp(self):
        super().setUp()
        self.add_symbols(WEEK_SYMBOLS)

    def test_the_week_question_finds_claim_week_first(self):
        found = self.expanded("when is the week claimed?")
        self.assertEqual(found[0], "claim_week")  # two words match, the others match one
        self.assertIn("due_week", found)
        self.assertNotIn("next_run", found)

    def test_a_question_with_no_matching_word_returns_nothing(self):
        self.assertEqual(self.expanded("what colour is the sky at night"), [])
        self.assertEqual(self.expanded("tell me about this"), [])
        self.assertEqual(self.expanded(""), [])

    def test_a_name_already_in_the_question_is_not_returned(self):
        found = self.expanded("where is claim_week used during the week")
        self.assertNotIn("claim_week", found)
        self.assertIn("due_week", found)
        self.assertNotIn("claim_week", self.expanded("WHERE IS CLAIM_WEEK USED DURING THE WEEK"))

    def test_file_names_count_too(self):
        self.assertIn("detect", self.expanded("which file detects things"))  # src/detect.cpp and detect.h

    def test_only_names_of_the_branch_are_ever_added(self):
        known = self.known_names()
        self.assertIn("claim_week", known)
        for question in ["when is the week claimed?", "how are faces detected and boxes drawn", "who runs the weekly sync",
                         "explain the cascade steps in detect", "why does frame processing take a run", "zebra quantum flux"]:
            for name in self.expanded(question):
                self.assertIn(name, known, f"{name!r} is not in the branch's symbols or file names ({question!r})")

    def test_other_branches_and_other_repositories_are_not_searched(self):
        self.add_symbols(["claim_week_elsewhere"], branch="other")
        self.assertNotIn("claim_week_elsewhere", self.expanded("when is the week claimed?"))
        with self.app.state.session_factory() as db:
            self.assertEqual(expand.expand(db, "no-such-repository", "main", "when is the week claimed?"), [])

    def test_the_result_is_bounded_and_the_limit_is_honoured(self):
        self.add_symbols([f"week_item_{n:03d}" for n in range(60)])
        found = self.expanded("when is the week claimed?")
        self.assertEqual(len(found), expand.MAX_NAMES)
        self.assertEqual(found[0], "claim_week")
        self.assertEqual(len(self.expanded("when is the week claimed?", limit=2)), 2)
        self.assertEqual(self.expanded("when is the week claimed?", limit=0), [])
        self.assertTrue(all(len(name) <= expand.MAX_NAME_CHARS for name in found))

    def test_names_that_are_not_identifiers_are_skipped(self):
        self.add_symbols(["Weekly report", "week (draft)", "w" * 80, "week_ok"], path="docs/notes.md")
        found = self.expanded("when is the weekly report week claimed?")
        self.assertIn("week_ok", found)
        self.assertEqual([name for name in found if " " in name or "(" in name or len(name) > expand.MAX_NAME_CHARS], [])

    def test_a_huge_symbol_table_is_read_only_through_files_named_after_the_question(self):
        self.add_symbols(["claim_week_here"], path="src/week_rules.py")
        self.add_symbols([f"claim_week_far_{n}" for n in range(12)], path="src/unrelated.py")
        everything = self.expanded("when is the week claimed?", limit=100)
        self.assertIn("claim_week_far_3", everything)
        with patch.object(expand, "MAX_SYMBOLS", 8):  # more symbols than that: only paths holding a question word
            narrowed = self.expanded("when is the week claimed?", limit=100)
        self.assertIn("claim_week_here", narrowed)
        self.assertNotIn("claim_week_far_3", narrowed)
        self.assertNotIn("claim_week", narrowed)  # its file, src/schedule.py, holds no question word


class ChatBase(ExpandBase):
    def embedded_text(self, message, **extra):
        """The chat answer and the text the search embedded first (the search text)."""
        with patch("app.routes.memory.embed", wraps=rag.embed) as embed:
            answer = self.chat(message, depth=extra.pop("depth", "low"), **extra)
        return answer, embed.call_args_list[0].args[0]


class ExpansionOffTest(ChatBase):
    def test_off_leaves_the_search_text_and_the_trace_alone(self):
        self.add_symbols(WEEK_SYMBOLS)
        answer, text = self.embedded_text("when is the week claimed?")
        self.assertEqual(text, "when is the week claimed?")
        self.assertEqual(answer["trace"]["expansion"], [])
        self.assertFalse(answer["trace"]["hint_used"])
        self.assertFalse(answer["trace"]["rerank_attempted"])

    def test_off_never_reads_the_symbol_table_for_a_question(self):
        with patch("app.routes.memory.expand") as expand_call:
            self.chat("when is the week claimed?", depth="low")
        expand_call.assert_not_called()


class ExpansionOnTest(ChatBase):
    options = {"query_expansion": "symbols"}

    def setUp(self):
        super().setUp()
        self.add_symbols(WEEK_SYMBOLS)

    def test_the_trace_lists_the_names_and_the_search_gets_them_after_the_question(self):
        answer, text = self.embedded_text("when is the week claimed?")
        self.assertEqual(answer["trace"]["expansion"][0], "claim_week")
        self.assertEqual(text, "when is the week claimed? " + " ".join(answer["trace"]["expansion"]))
        self.assertTrue(set(answer["trace"]["expansion"]) <= self.known_names())
        row = self.listed()[0]
        self.assertEqual(row["question"], "when is the week claimed?")  # the question itself is stored as asked

    def test_a_question_that_matches_nothing_is_searched_exactly_as_asked(self):
        answer, text = self.embedded_text("what colour is the sky at night")
        self.assertEqual(text, "what colour is the sky at night")
        self.assertEqual(answer["trace"]["expansion"], [])

    def test_a_vague_question_is_not_expanded(self):
        with patch("app.routes.memory.expand") as expand_call:
            answer = self.chat("tell me about this", depth="low")
        expand_call.assert_not_called()
        self.assertEqual(answer["trace"]["expansion"], [])

    def test_the_remote_hint_still_comes_after_the_expansion(self):
        with patch("app.routes.memory.query_hint", return_value="cascade classifier") as hint:
            answer, text = self.embedded_text("when is the week claimed?", depth="high")
        hint.assert_called_once()
        self.assertTrue(answer["trace"]["hint_used"])
        self.assertEqual(text, "when is the week claimed? " + " ".join(answer["trace"]["expansion"]) + " cascade classifier")

    def test_an_empty_hint_is_not_reported_as_used(self):
        with patch("app.routes.memory.query_hint", return_value=""):
            answer, text = self.embedded_text("when is the week claimed?", depth="high")
        self.assertFalse(answer["trace"]["hint_used"])
        self.assertEqual(text, "when is the week claimed? " + " ".join(answer["trace"]["expansion"]))


class HintDefaultTest(ChatBase):
    def test_the_hint_flag_is_false_at_low_and_without_a_hint(self):
        with patch("app.routes.memory.query_hint", return_value="") as hint:
            low = self.chat("where is detectFaces called", depth="low")
            high = self.chat("where is drawBoxes called", depth="high")
        self.assertEqual(hint.call_count, 1)  # only High asks
        self.assertFalse(low["trace"]["hint_used"])
        self.assertFalse(high["trace"]["hint_used"])


class RerankTraceTest(ChatBase):
    options = {"rerank_model": "some/cross-encoder"}

    def test_attempted_means_a_model_is_named_and_the_depth_is_not_low(self):
        with patch("app.rerank.get_model", return_value=None):  # nothing is loaded: ranking stays as it was
            low = self.chat("where is detectFaces called", depth="low")
            medium = self.chat("how does drawBoxes work", depth="medium")
        self.assertFalse(low["trace"]["rerank_attempted"])
        self.assertTrue(medium["trace"]["rerank_attempted"])


class RerankLoadedTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(rerank._FAILED.clear)
        rerank._FAILED.clear()

    def test_with_no_model_it_is_false_and_touches_nothing(self):
        with patch("app.rerank._load") as load:
            self.assertFalse(rerank.loaded(Settings("sqlite://", SECRET)))
        load.assert_not_called()
        load.cache_info.assert_not_called()

    def test_it_never_loads_and_never_imports_the_model_library(self):
        settings = Settings("sqlite://", SECRET, rerank_model="some/cross-encoder")
        with patch("app.rerank._load") as load, patch.dict(sys.modules, {"sentence_transformers": None}):
            load.cache_info.return_value = MagicMock(currsize=0)
            self.assertFalse(rerank.loaded(settings))
            load.cache_info.return_value = MagicMock(currsize=1)
            self.assertTrue(rerank.loaded(settings))
        load.assert_not_called()  # cache_info was read, the function itself never ran

    def test_a_model_that_failed_to_load_is_not_loaded(self):
        settings = Settings("sqlite://", SECRET, rerank_model="some/cross-encoder")
        rerank._FAILED.add("some/cross-encoder")
        with patch("app.rerank._load") as load:
            load.cache_info.return_value = MagicMock(currsize=1)
            self.assertFalse(rerank.loaded(settings))


class RerankHealthTest(ExpandBase):
    def test_the_default_report_says_not_configured_and_not_loaded(self):
        self.assertEqual(health.reranker_status(Settings("sqlite://", SECRET)), {"configured": False, "loaded": False})
        body = self.client.get("/health").json()
        self.assertEqual(body["reranker"], {"configured": False, "loaded": False})
        self.assertEqual(body["query_expansion"], "off")

    def test_configured_and_loaded_are_reported_without_the_name_or_a_path(self):
        settings = Settings("sqlite://", SECRET, rerank_model="C:/models/secret-cross-encoder")
        with patch("app.rerank.loaded", return_value=False):
            self.assertEqual(health.reranker_status(settings), {"configured": True, "loaded": False})
        with patch("app.rerank.loaded", return_value=True):
            report = health.reranker_status(settings)
        self.assertEqual(report, {"configured": True, "loaded": True})
        self.assertNotIn("secret-cross-encoder", json.dumps(report))


class WarmUpTest(unittest.TestCase):
    def test_no_model_means_no_reranker_load(self):
        with patch("app.rerank.get_model") as get_model:
            health.warm(Settings("sqlite://", SECRET))
        get_model.assert_not_called()

    def test_a_named_model_is_loaded_after_the_embedding_model(self):
        calls = []
        settings = Settings("sqlite://", SECRET, rerank_model="some/cross-encoder", embedding_model="some/embedder")
        with patch("app.rag.embed", side_effect=lambda *a, **k: calls.append("embed")), \
                patch("app.rerank.get_model", side_effect=lambda *a, **k: calls.append("rerank")):
            health.warm(settings)
        self.assertEqual(calls, ["embed", "rerank"])

    def test_a_failing_reranker_never_stops_the_warm_up(self):
        settings = Settings("sqlite://", SECRET, rerank_model="some/cross-encoder")
        with patch("app.rerank.get_model", side_effect=RuntimeError("boom")), \
                patch("app.local_models.warm") as local_warm:
            health.warm(settings)
        local_warm.assert_called_once()

    def test_a_slow_reranker_load_does_not_hold_up_start_up_or_health(self):
        started, release = threading.Event(), threading.Event()

        def slow(settings):
            started.set()
            release.wait(10)

        with tempfile.TemporaryDirectory() as folder:
            url = f"sqlite:///{(Path(folder) / 'warm.db').as_posix()}"
            app = create_app(Settings(url, SECRET, warm_model=True, rerank_model="some/cross-encoder"))
            try:
                with patch("app.rerank.get_model", side_effect=slow), TestClient(app) as client:
                    self.assertTrue(started.wait(5), "the warm-up thread never started")
                    body = client.get("/health").json()  # answered while the load is still running
                    release.set()
            finally:
                release.set()
                app.state.engine.dispose()
        self.assertEqual(body["reranker"], {"configured": True, "loaded": False})


class EvalScriptTest(unittest.TestCase):
    def test_help_lists_compare(self):
        done = run_script("eval_repo.py", "--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--compare", done.stdout)
        self.assertIn("--rerank-model", done.stdout)

    def test_compare_rerank_without_a_model_is_refused_before_anything_is_touched(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "eval.db"
            db.write_bytes(b"keep me")
            done = run_script("eval_repo.py", "--compare", "rerank", "--db", str(db))
            self.assertEqual(done.returncode, 2)
            self.assertIn("--rerank-model", done.stderr)
            self.assertEqual(db.read_bytes(), b"keep me")  # the old database is deleted only after the arguments pass

    def test_the_default_is_none(self):
        done = run_script("eval_repo.py", "--compare", "sideways")
        self.assertEqual(done.returncode, 2)
        self.assertIn("none", done.stderr)

    def test_percentile_is_nearest_rank(self):
        self.assertEqual(eval_repo.percentile([], .95), 0.0)
        self.assertEqual(eval_repo.percentile([3.0], .95), 3.0)
        self.assertEqual(eval_repo.percentile([1, 2, 3, 4, 5, 6], .5), 3)
        self.assertEqual(eval_repo.percentile([1, 2, 3, 4, 5, 6], .95), 6)

    def settings(self, **extra):
        return Settings("sqlite://", SECRET, warm_model=True, query_expansion="symbols", rerank_model="x", **extra)

    def test_every_hint_arm_starts_with_no_key_no_local_model_and_nothing_switched_on(self):
        base = self.settings(groq_api_key="gsk_" + "x" * 30, ollama_model="m", local_tasks=("rewrite",))
        with patch("app.local_models.is_ready", return_value=True):
            arms, skipped = eval_repo.build_arms("hint", base, "high", "")
        self.assertEqual(list(arms), ["off", "symbols", "remote", "local"])
        self.assertEqual(skipped, {})
        for name in ("off", "symbols", "local"):
            self.assertEqual((arms[name].groq_api_key, arms[name].gemini_api_key), ("", ""), name)
        for name in ("off", "symbols", "remote"):
            self.assertEqual(arms[name].local_tasks, (), name)
        self.assertEqual((arms["off"].query_expansion, arms["symbols"].query_expansion, arms["remote"].query_expansion),
                         ("off", "symbols", "off"))
        self.assertTrue(arms["remote"].groq_api_key)
        self.assertEqual(arms["local"].local_tasks, ("rewrite",))
        self.assertTrue(all(arm.rerank_model == "" and arm.warm_model is False for arm in arms.values()))

    def test_arms_that_cannot_run_are_skipped_with_a_reason(self):
        base = self.settings()
        arms, skipped = eval_repo.build_arms("hint", base, "high", "")
        self.assertEqual(list(arms), ["off", "symbols"])
        self.assertIn("key", skipped["remote"])
        self.assertIn("DEVHIVE_OLLAMA_MODEL", skipped["local"])
        with patch("app.local_models.is_ready", return_value=False):
            _, skipped = eval_repo.build_arms("hint", self.settings(ollama_model="m"), "high", "")
        self.assertIn("not ready", skipped["local"])
        arms, skipped = eval_repo.build_arms("hint", self.settings(groq_api_key="gsk_" + "x" * 30), "medium", "")
        self.assertEqual(list(arms), ["off", "symbols"])
        self.assertEqual(set(skipped), {"remote", "local"})

    def test_the_rerank_arm_needs_a_model_that_loads(self):
        with patch("app.rerank.get_model", return_value=None):
            arms, skipped = eval_repo.build_arms("rerank", self.settings(), "medium", "some/cross-encoder")
        self.assertEqual(list(arms), ["off"])
        self.assertIn("could not be loaded", skipped["on"])
        with patch("app.rerank.get_model", return_value=object()):
            arms, skipped = eval_repo.build_arms("rerank", self.settings(), "medium", "some/cross-encoder")
        self.assertEqual(list(arms), ["off", "on"])
        self.assertEqual((arms["off"].rerank_model, arms["on"].rerank_model), ("", "some/cross-encoder"))
        self.assertEqual(skipped, {})


class CompareOnAThrowawayBranchTest(ExpandBase):
    """The comparison runs end to end on the test repository (not the real one): this checks the plumbing and the
    table, and says nothing about retrieval quality."""
    options = {"query_expansion": "off"}

    def setUp(self):
        super().setUp()
        self.add_symbols(WEEK_SYMBOLS)
        self.addCleanup(rerank._FAILED.clear)

    def run_compare(self, kind, **extra):
        args = Namespace(branch="main", compare_depth="medium", rerank_model="some/cross-encoder")
        base = Settings(self.db_url, SECRET, **extra)
        questions = [("where is detectFaces called", "detect.cpp"), ("how does drawBoxes work", "detect.cpp"),
                     ("when is the week claimed?", "schedule.py"), ("nothing here", None)]
        out = io.StringIO()
        with patch.object(eval_repo, "QUESTIONS", questions), patch("app.rerank.get_model", return_value=object()), \
                patch("app.rerank.rerank", side_effect=lambda q, ranked, *a, **k: ranked), \
                patch("app.retrieval.rerank", side_effect=lambda q, ranked, *a, **k: ranked), \
                contextlib.redirect_stdout(out):
            code = eval_repo.compare_arms(kind, base, args, {"email": "owner@example.com", "password": "very-long-test-password"})
        return code, out.getvalue()

    def test_the_hint_comparison_prints_every_arm_and_a_per_question_table(self):
        code, text = self.run_compare("hint")
        self.assertEqual(code, 0, text)
        self.assertIn("compare hint at depth medium: 3 pointed questions", text)
        for arm in ("off", "symbols"):
            self.assertRegex(text, rf"(?m)^{arm}\s+3 ")
        self.assertIn("arm 'remote' SKIPPED", text)       # a search hint exists only from High
        self.assertIn("arm 'local' SKIPPED", text)
        self.assertIn("recall@3", text)
        self.assertIn("MRR", text)
        self.assertIn("p95 s", text)
        self.assertIn("where is detectFaces called", text)
        self.assertIn("Sample: 3 questions", text)
        self.assertIn("Plan rule (hint and symbols)", text)

    def test_the_rerank_comparison_runs_both_arms(self):
        code, text = self.run_compare("rerank")
        self.assertEqual(code, 0, text)
        for arm in ("off", "on"):
            self.assertRegex(text, rf"(?m)^{arm}\s+3 ")
        self.assertIn("Plan rule (reranker)", text)

    def test_arms_that_make_no_model_call_for_the_answer(self):
        with patch("app.providers.httpx.post") as post:
            self.run_compare("hint")
        post.assert_not_called()


class MeasureScriptTest(unittest.TestCase):
    def test_summaries_without_a_db_exits_with_an_error(self):
        done = run_script("measure_local.py", "summaries", "--repo-id", "r", "--branch", "main", "--out", "x")
        self.assertEqual(done.returncode, 2)
        self.assertIn("--db", done.stderr)

    def test_a_missing_database_file_is_refused(self):
        done = run_script("measure_local.py", "summaries", "--db", str(BACKEND / "no-such.db"), "--repo-id", "r",
                          "--branch", "main", "--out", "x")
        self.assertEqual(done.returncode, 2)
        self.assertIn("not a file", done.stderr)

    def test_invented_words_counts_names_that_are_not_in_the_code(self):
        seen = "### src/a.py\nint detectFaces(Mat frame)"
        every, code_shaped = measure_local.invented_words("Detects faces with detectFaces and warp_frame_fast.", seen)
        # "faces" counts as shown (it sits inside detectFaces); "and" is under four letters
        self.assertEqual(every, ["Detects", "with", "warp_frame_fast"])
        self.assertEqual(code_shaped, ["warp_frame_fast"])

    def test_the_rule_is_printed_as_the_plan_words_it(self):
        self.assertEqual(measure_local.RULE, "enable summarize locally when parse success >= 90% and the blind rating "
                                             "is within one point of remote")


class SummariesBase(ExpandBase):
    def setUp(self):
        super().setUp()
        for bucket in providers.BUCKETS.values():
            bucket.clear()
        local_models._cache.clear()
        self.addCleanup(local_models._cache.clear)
        self.out = Path(self.tmp.name) / "out"
        self.args = Namespace(db=str(Path(self.tmp.name) / "test.db"), repo_id=self.repo_id, branch="main", files=5,
                              out=str(self.out), seed=7)

    def run_summaries(self, local_text, remote_text, model="qwen-test", gemini=GEMINI_KEY, local_up=True, files=None):
        settings = Settings(self.db_url, SECRET, ollama_model=model, local_tasks=("summarize",), gemini_api_key=gemini)
        posted = []

        def post(url, **kwargs):
            prompt = kwargs["json"]["messages"][-1]["content"]
            paths = [line[4:].strip() for line in prompt.splitlines() if line.startswith("### ")]
            posted.append(url)
            if str(url).endswith("/api/chat"):
                if local_text.startswith("RAW:"):  # a reply that is not in the `path | sentence` format
                    return local_reply(local_text[4:])
                return local_reply("\n".join(f"{path} | {local_text}" for path in paths))
            return httpx.Response(200, request=httpx.Request("POST", url), json={
                "choices": [{"message": {"content": "\n".join(f"{path} | {remote_text}" for path in paths)}}],
                "usage": {"total_tokens": 99}})

        before = hashlib.sha256(Path(self.args.db).read_bytes()).hexdigest()
        out, err = io.StringIO(), io.StringIO()
        with patch("app.config.Settings.from_env", return_value=settings), \
                patch("app.local_models.httpx.get", return_value=tags(model) if local_up else tags()), \
                patch("app.providers.httpx.post", side_effect=post), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = measure_local.summaries_command(self.args)
        after = hashlib.sha256(Path(self.args.db).read_bytes()).hexdigest()
        return code, out.getvalue(), err.getvalue(), posted, before == after


class SummariesTest(SummariesBase):
    def test_both_sides_are_asked_and_a_blind_sheet_and_key_are_written(self):
        code, text, err, posted, unchanged = self.run_summaries("Finds faces in a frame.", "Detects faces and draws boxes.")
        self.assertEqual(code, 0, err + text)
        self.assertTrue(unchanged, "the database must not be written to")
        self.assertTrue(any(str(url).endswith("/api/chat") for url in posted))
        self.assertTrue(any(str(url).startswith("https://generativelanguage") for url in posted))
        self.assertRegex(text, r"local: \d+ of \d+ files parsed = 100%")
        self.assertRegex(text, r"remote: \d+ of \d+ files parsed = 100%")
        self.assertIn("real call(s)", text)
        self.assertIn("code-shaped names only", text)
        self.assertIn("enable summarize locally when parse success >= 90% and the blind rating is within one point of remote", text)
        self.assertNotIn("FAKE", text)
        self.assertNotIn(GEMINI_KEY, text + err)
        sheet = (self.out / "summaries-blind.md").read_text(encoding="utf-8")
        key = json.loads((self.out / "summaries-key.json").read_text(encoding="utf-8"))
        self.assertEqual(key["seed"], 7)
        self.assertFalse(key["measuring_fake"])
        self.assertTrue(key["files"])
        for path, sides in key["files"].items():
            self.assertEqual(sorted(sides.values()), ["local", "remote"])
            self.assertIn(f"## ", sheet)
            self.assertIn(path, sheet)
        # the sheet never says which side is which
        self.assertNotIn("local", sheet.lower().replace("locally", ""))
        self.assertNotIn("remote", sheet.lower())
        for sentence in ("Finds faces in a frame.", "Detects faces and draws boxes."):
            self.assertIn(sentence, sheet)

    def test_the_order_is_seeded_and_mixed(self):
        first = self.run_summaries("Local one.", "Remote one.")
        orders = json.loads((self.out / "summaries-key.json").read_text(encoding="utf-8"))["files"]
        self.run_summaries("Local one.", "Remote one.")
        again = json.loads((self.out / "summaries-key.json").read_text(encoding="utf-8"))["files"]
        self.assertEqual(first[0], 0)
        self.assertEqual(orders, again)
        self.args.seed = 8
        self.run_summaries("Local one.", "Remote one.")
        other = json.loads((self.out / "summaries-key.json").read_text(encoding="utf-8"))["files"]
        self.assertEqual(set(other), set(orders))

    def test_a_reply_that_does_not_parse_lowers_the_rate(self):
        code, text, err, _, _ = self.run_summaries("RAW:Sure, here are your summaries.", "Detects faces.")
        self.assertEqual(code, 0, err)
        self.assertRegex(text, r"local: 0 of \d+ files parsed = 0%")
        self.assertRegex(text, r"remote: \d+ of \d+ files parsed = 100%")

    def test_words_missing_from_the_code_are_counted(self):
        _, text, _, _, _ = self.run_summaries("Uses warp_frame_fast_path everywhere.", "Detects faces.")
        self.assertRegex(text, r"code-shaped names only: [1-9]")

    def test_the_fake_server_is_called_the_fake(self):
        code, text, err, _, _ = self.run_summaries("Canned local summary of detect.cpp.", "Detects faces.", model="fake-model")
        self.assertEqual(code, 0, err)
        self.assertIn("FAKE Ollama", text)
        self.assertTrue(json.loads((self.out / "summaries-key.json").read_text(encoding="utf-8"))["measuring_fake"])
        self.assertIn("fake server", (self.out / "summaries-blind.md").read_text(encoding="utf-8"))
        code, text, err, _, _ = self.run_summaries("Canned local summary of x.", "Detects faces.", model="qwen-test")
        self.assertIn("FAKE Ollama", text)  # the canned text gives the fake away even under a real-looking model name

    def test_no_ready_local_model_means_no_call_at_all(self):
        code, text, err, posted, _ = self.run_summaries("x", "y", local_up=False)
        self.assertEqual(code, 2)
        self.assertEqual(posted, [])
        self.assertIn("local side is not ready", err)

    def test_no_remote_key_means_no_call_at_all(self):
        code, text, err, posted, _ = self.run_summaries("x", "y", gemini="")
        self.assertEqual(code, 2)
        self.assertEqual(posted, [])
        self.assertIn("remote side has no key", err)

    def test_an_unknown_repository_is_reported(self):
        self.args.repo_id = "nothing"
        code, _, err, posted, _ = self.run_summaries("x", "y")
        self.assertEqual(code, 2)
        self.assertIn("no indexed files", err)
        self.assertEqual(posted, [])


if __name__ == "__main__":
    unittest.main()
