"""The intent head: a small trained check on the rules' no-AI answers (WP-B08).

The hashing (lexical) embedder is used throughout, so no embedding model is needed. The heads in these tests are
hand-made (zero weights and a chosen bias, so the confidence is known exactly) or trained on a tiny temporary file;
none of them says anything about real accuracy.
"""

import contextlib
import importlib.util
import io
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

import numpy as np
from app import health, intent_model, llm, providers, query, rag
from app.config import Settings
from app.models import QuestionLog
from sqlalchemy import select
from test_questions import QuestionBase, groq_reply

SECRET = "testing-secret-at-least-32-characters-long"
BACKEND = Path(__file__).resolve().parents[1]
LEXICAL = "lexical-v6"
WIDTH = intent_model.WIDTH


def script(name: str):
    spec = importlib.util.spec_from_file_location(name, BACKEND / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


train_intent, eval_intent, make_intent_data = script("train_intent"), script("eval_intent"), script("make_intent_data")


def settings(mode="shadow", model="", **extra):
    return Settings("sqlite://", SECRET, embedding_model=model, intent_model=mode, **extra)


def write_head(path: Path, bias=(0.0, 0.0, 0.0), *, weights=None, profile=LEXICAL, **override) -> Path:
    """A hand-made artifact. With zero weights the answer depends on the bias alone."""
    data = {"format": intent_model.FORMAT, "labels": list(intent_model.LABELS), "embedding_profile": profile,
            "features": intent_model.FEATURES, "weights": weights if weights is not None else [[0.0] * WIDTH] * 3,
            "bias": list(bias), "trained_at": "2026-11-22T12:00:00+00:00", "train_rows": 0, "seed": 7, "l2": 0.001,
            "epochs": 400, "template_holdout": {"rows": 0, "macro_f1": None, "false_skip_rate": None, "note": "hand-made"}}
    data.update(override)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def bias_for(label: str, confidence: float) -> tuple[float, float, float]:
    """A bias that makes `label` win with exactly this probability when every weight is zero."""
    other = (1 - confidence) / 2
    high = math.log(confidence / other)
    return tuple(high if name == label else 0.0 for name in intent_model.LABELS)


class RuleBitsTest(unittest.TestCase):
    def test_ten_bits_in_the_documented_order(self):
        self.assertEqual(intent_model.RULE_FEATURES, ("rule_show", "rule_history", "explain_words", "flow_words", "broad",
                                                      "vague", "has_identifier", "starts_who_when", "short", "long"))
        cases = {
            # show rule, short, a camelCase name
            "Where is detectFaces implemented?": [1, 0, 0, 0, 0, 0, 1, 0, 1, 0],
            # history rule, starts with who, a file name, short
            "Who changed scheduler.py?": [0, 1, 0, 0, 0, 0, 1, 1, 1, 0],
            # explain and flow words, broad word, no identifier, fifteen words or more
            "How does the end to end flow of a question go through the whole pipeline in great detail for big repositories":
                [0, 0, 1, 1, 1, 0, 0, 0, 0, 1],
        }
        for question, bits in cases.items():
            with self.subTest(question):
                self.assertEqual(intent_model.rule_bits(question), [float(b) for b in bits])

    def test_vague_and_the_feature_vector(self):
        self.assertEqual(intent_model.rule_bits("tell me about this")[5], 1.0)
        vector = [0.5] * rag.DIM
        row = intent_model.features("Where is detectFaces implemented?", vector)
        self.assertEqual(len(row), WIDTH)
        self.assertEqual(row[:rag.DIM], vector)
        self.assertEqual(len(intent_model.FEATURES), 11)  # "emb:384" and ten named bits


class ArtifactTest(unittest.TestCase):
    def setUp(self):
        intent_model._cache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "head.json"
        patcher = patch.object(intent_model, "ARTIFACT", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def varied_head(self):
        weights = [[((row + 1) * (col % 7) - 3) / 100 for col in range(WIDTH)] for row in range(3)]
        return write_head(self.path, (0.1, -0.2, 0.3), weights=weights), weights

    def test_a_hand_made_head_gives_the_same_label_and_confidence_every_time(self):
        _, weights = self.varied_head()
        vector = [0.01 * (i % 5) for i in range(rag.DIM)]
        runs = []
        for _ in range(3):
            with patch("app.rag.embed", return_value=vector):
                runs.append(intent_model.judge(settings(), "Where is detectFaces implemented?", "show", "low"))
        self.assertEqual(runs[0], runs[1])
        self.assertEqual(runs[1], runs[2])
        # An independent calculation from the file's numbers.
        row = np.array(vector + intent_model.rule_bits("Where is detectFaces implemented?"))
        logits = np.array(weights) @ row + np.array([0.1, -0.2, 0.3])
        probability = np.exp(logits - logits.max()) / np.exp(logits - logits.max()).sum()
        self.assertEqual(runs[0]["label"], intent_model.LABELS[int(np.argmax(probability))])
        self.assertAlmostEqual(runs[0]["confidence"], float(probability.max()), places=4)
        self.assertEqual(set(runs[0]), {"mode", "label", "confidence", "agrees"})
        self.assertEqual(runs[0]["mode"], "shadow")

    def test_agrees_compares_with_the_rules_choice_at_that_depth(self):
        write_head(self.path, bias_for("direct_show", 0.9))
        question = "Where is detectFaces implemented?"
        self.assertTrue(intent_model.judge(settings(), question, "show", "low")["agrees"])
        self.assertFalse(intent_model.judge(settings(), question, "show", "high")["agrees"])  # rules send High to the model
        self.assertFalse(intent_model.judge(settings(), question, "explain", "low")["agrees"])
        write_head(self.path, bias_for("needs_model", 0.9))
        self.assertTrue(intent_model.judge(settings(), question, "show", "high")["agrees"])
        self.assertTrue(intent_model.judge(settings(), question, "overview", "low")["agrees"])
        self.assertFalse(intent_model.judge(settings(), question, "show", "low")["agrees"])

    def test_a_wrong_format_or_a_different_embedding_profile_means_no_head(self):
        write_head(self.path)
        self.assertIsNotNone(intent_model.load(settings()))
        write_head(self.path, format="devhive-intent-head/2")
        self.assertIsNone(intent_model.load(settings()))
        write_head(self.path, profile="semantic-v6:sentence-transformers/all-MiniLM-L6-v2")
        self.assertIsNone(intent_model.load(settings()))  # lexical embedding in use
        self.assertIsNotNone(intent_model.load(settings(model="sentence-transformers/all-MiniLM-L6-v2")))
        self.assertIsNone(intent_model.load(settings(model="another/model")))

    def test_a_missing_or_corrupt_or_wrongly_shaped_file_means_no_head(self):
        self.assertIsNone(intent_model.load(settings()))  # missing
        self.path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(intent_model.load(settings()))
        self.path.write_text("[]", encoding="utf-8")
        self.assertIsNone(intent_model.load(settings()))
        write_head(self.path, weights=[[0.0] * (WIDTH - 1)] * 3)
        self.assertIsNone(intent_model.load(settings()))
        write_head(self.path, bias=(0.0, 0.0))
        self.assertIsNone(intent_model.load(settings()))
        write_head(self.path, labels=["direct_history", "direct_show", "needs_model"])
        self.assertIsNone(intent_model.load(settings()))
        write_head(self.path, features=["emb:384"])
        self.assertIsNone(intent_model.load(settings()))
        with patch("app.rag.embed") as embed:
            self.assertIsNone(intent_model.judge(settings(), "Where is x_y defined?", "show", "low"))
            embed.assert_not_called()

    def test_the_file_is_cached_by_modified_time_and_read_again_when_it_changes(self):
        write_head(self.path)
        first = intent_model.load(settings())
        self.assertIs(intent_model.load(settings()), first)
        with patch.object(Path, "read_text", side_effect=AssertionError("read again")):
            self.assertIs(intent_model.load(settings()), first)
        write_head(self.path, bias_for("needs_model", 0.9))
        os.utime(self.path, ns=(1, 2_000_000_000))  # a different modified time, whatever the clock resolution
        self.assertIsNot(intent_model.load(settings()), first)

    def test_off_never_embeds_and_never_loads(self):
        write_head(self.path)
        with patch("app.rag.embed") as embed:
            self.assertIsNone(intent_model.judge(settings("off"), "Where is detectFaces implemented?", "show", "low"))
            embed.assert_not_called()
        self.assertIsNone(intent_model.load(settings("off")))
        self.assertIsNotNone(intent_model.load(settings("shadow")))
        self.assertIsNotNone(intent_model.load(settings("on")))

    def test_an_embedding_function_that_fails_leaves_the_rules_in_charge(self):
        write_head(self.path)
        with patch("app.rag.embed", side_effect=RuntimeError("model not available")):
            self.assertIsNone(intent_model.judge(settings(), "Where is detectFaces implemented?", "show", "low"))

    def test_health_reports_the_mode_and_whether_the_head_is_usable(self):
        self.assertEqual(health.intent_model_status(settings("off")), {"mode": "off", "ready": False})
        self.assertEqual(health.intent_model_status(settings("shadow")), {"mode": "shadow", "ready": False})  # no file
        write_head(self.path)
        self.assertEqual(health.intent_model_status(settings("shadow")), {"mode": "shadow", "ready": True})
        self.assertEqual(health.intent_model_status(settings("off")), {"mode": "off", "ready": False})
        write_head(self.path, profile="semantic-v6:some/model")
        self.assertEqual(health.intent_model_status(settings("on")), {"mode": "on", "ready": False})  # another profile

    def test_the_metric_helpers(self):
        truth = ["direct_show", "direct_show", "direct_history", "needs_model", "needs_model", "needs_model"]
        self.assertEqual(intent_model.macro_f1(truth, truth), 1.0)
        guess = ["direct_show", "needs_model", "direct_history", "needs_model", "direct_show", "needs_model"]
        self.assertAlmostEqual(intent_model.macro_f1(truth, guess), (0.5 + 1.0 + 2 * 2 / (2 * 2 + 1 + 1)) / 3 - 0.0, places=6)
        self.assertAlmostEqual(intent_model.false_skip_rate(truth, guess), 1 / 3)
        self.assertIsNone(intent_model.false_skip_rate(["direct_show"], ["direct_show"]))


class HeadChat(QuestionBase):
    """Chats against a real app (hashing embedder) with a hand-made head. Subclasses choose the mode."""

    mode = "shadow"
    SHOW = "Where is drawBoxes implemented?"

    @classmethod
    def setUpClass(cls):
        cls.options = {**QuestionBase.options, "intent_model": cls.mode}

    def setUp(self):
        intent_model._cache.clear()
        self.head_dir = tempfile.TemporaryDirectory()
        self.head_path = Path(self.head_dir.name) / "head.json"
        write_head(self.head_path, bias_for("needs_model", 0.99))
        patcher = patch.object(intent_model, "ARTIFACT", self.head_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.head_dir.cleanup)
        super().setUp()

    def head(self, label, confidence, **override):
        write_head(self.head_path, bias_for(label, confidence), **override)
        intent_model._cache.clear()

    def ask(self, message, depth="low", calls=None):
        providers.BUCKETS["groq"].clear()  # many mocked answers in one test would otherwise use up the token budget
        llm._calls.clear()  # ... and the per-user limit of 20 questions a minute
        with patch("app.providers.httpx.post", return_value=groq_reply()) as post:
            answer = self.chat(message, depth=depth)
        if calls is not None:
            self.assertEqual(post.call_count > 0, calls, f"model called: {post.call_count}")
        return answer


class ShadowChatTest(HeadChat):
    mode = "shadow"

    def test_a_head_that_disagrees_changes_nothing_but_the_record(self):
        answer = self.ask(self.SHOW, calls=False)  # the head says needs_model; no model is called
        self.assertEqual((answer["retrieval"]["routed"], answer["llm_status"]), ("show", "not_needed"))
        verdict = answer["trace"]["intent_model"]
        self.assertEqual((verdict["mode"], verdict["label"], verdict["agrees"]), ("shadow", "needs_model", False))
        self.assertGreater(verdict["confidence"], 0.98)
        with self.app.state.session_factory() as db:
            row = db.get(QuestionLog, answer["question_id"])
            self.assertEqual(row.intent_model, "needs_model")
            self.assertAlmostEqual(row.intent_model_confidence, verdict["confidence"])
            self.assertEqual(json.loads(row.trace_json)["intent_model"]["agrees"], False)

    def test_an_agreeing_head_is_recorded_as_agreeing(self):
        self.head("direct_show", 0.95)
        verdict = self.ask(self.SHOW, calls=False)["trace"]["intent_model"]
        self.assertEqual((verdict["label"], verdict["confidence"], verdict["agrees"]), ("direct_show", 0.95, True))

    def test_a_model_question_is_still_answered_by_the_model_whatever_the_head_says(self):
        self.head("direct_show", 0.99)
        answer = self.ask("How does detectFaces work?", calls=True)
        self.assertEqual(answer["retrieval"]["routed"], "ai")
        self.assertEqual(answer["trace"]["intent_model"]["agrees"], False)  # recorded, not obeyed

    def test_no_usable_head_means_no_record_and_no_change(self):
        self.head_path.write_text("{broken", encoding="utf-8")
        intent_model._cache.clear()
        answer = self.ask(self.SHOW, calls=False)
        self.assertEqual(answer["retrieval"]["routed"], "show")
        self.assertIsNone(answer["trace"]["intent_model"])
        with self.app.state.session_factory() as db:
            self.assertIsNone(db.scalars(select(QuestionLog)).first().intent_model)


class OnChatTest(HeadChat):
    mode = "on"

    def test_a_head_that_wants_the_model_vetoes_the_no_ai_answer(self):
        answer = self.ask(self.SHOW, calls=True)
        self.assertEqual(answer["retrieval"]["routed"], "ai")
        self.assertEqual(answer["llm_provider"], "groq")
        self.assertEqual(answer["trace"]["routed"], "ai")
        verdict = answer["trace"]["intent_model"]
        self.assertEqual((verdict["mode"], verdict["label"], verdict["agrees"]), ("on", "needs_model", False))
        with self.app.state.session_factory() as db:
            self.assertEqual(db.scalars(select(QuestionLog)).first().intent_model, "needs_model")

    def test_an_agreeing_confident_head_keeps_the_no_ai_answer(self):
        self.head("direct_show", 0.95)
        answer = self.ask(self.SHOW, calls=False)
        self.assertEqual((answer["retrieval"]["routed"], answer["llm_status"]), ("show", "not_needed"))
        self.assertEqual(answer["trace"]["intent_model"]["agrees"], True)

    def test_the_history_answer_is_kept_or_vetoed_the_same_way(self):
        question = "Who changed detectFaces and when?"
        self.head("direct_history", 0.9)
        self.assertEqual(self.ask(question, depth="medium", calls=False)["retrieval"]["routed"], "history")
        self.head("direct_show", 0.9)  # confident, but about the other kind of answer
        self.assertEqual(self.ask(question + " Please", depth="medium", calls=True)["retrieval"]["routed"], "ai")

    def test_an_agreeing_head_below_the_threshold_still_vetoes(self):
        self.assertEqual(self.app.state.settings.intent_threshold, 0.8)
        self.head("direct_show", 0.7)
        answer = self.ask(self.SHOW, calls=True)
        self.assertEqual(answer["retrieval"]["routed"], "ai")
        self.assertEqual(answer["trace"]["intent_model"]["agrees"], True)  # agreed, but not sure enough

    def test_the_head_can_only_veto_it_never_creates_a_no_ai_answer(self):
        """Whatever a very sure head says, a question the rules send to the model is still answered by the model.
        (A head that says needs_model "agrees" with the rules here, so this also catches a no-AI answer made by agreement.)"""
        panel = [("How does detectFaces work?", "low"), ("How does detectFaces work?", "medium"),
                 ("What does each folder do?", "low"), ("Explain the whole structure of this repository", "medium"),
                 ("Why does drawBoxes need a frame?", "low"), ("Who calls detectFaces?", "low"),
                 (self.SHOW, "high"), ("Show me the code for drawBoxes", "high"),
                 ("Who changed detectFaces and when?", "high")]
        for label in intent_model.LABELS:
            self.head(label, 0.99)
            for question, depth in panel:
                with self.subTest(label=label, question=question, depth=depth):
                    understood = query.understand(question)
                    self.assertFalse(query.skips_ai(understood.intent, depth) and not understood.vague)  # the rules say model
                    answer = self.ask(f"{question} ({label})", depth=depth, calls=True)  # a new wording each time: no cache hit
                    self.assertEqual(answer["retrieval"]["routed"], "ai")
                    self.assertEqual(answer["trace"]["routed"], "ai")

    def test_without_a_usable_head_the_rules_decide_as_before(self):
        cases = {"a missing file": lambda: self.head_path.unlink(),
                 "a corrupt file": lambda: self.head_path.write_text("{broken", encoding="utf-8"),
                 "another embedding profile": lambda: write_head(self.head_path, profile="semantic-v6:some/model")}
        for number, (name, damage) in enumerate(cases.items()):
            with self.subTest(name):
                self.head("needs_model", 0.99)
                damage()
                intent_model._cache.clear()
                answer = self.ask(f"Where is drawBoxes implemented, case {number}?", calls=False)
                self.assertEqual(answer["retrieval"]["routed"], "show")
                self.assertIsNone(answer["trace"]["intent_model"])

    def test_without_an_embedding_function_the_rules_decide_as_before(self):
        broken = SimpleNamespace(embed=MagicMock(side_effect=RuntimeError("no model")), embedding_profile=rag.embedding_profile)
        with patch.object(intent_model, "rag", broken):
            answer = self.ask(self.SHOW, calls=False)
        broken.embed.assert_called()  # it was tried
        self.assertEqual(answer["retrieval"]["routed"], "show")
        self.assertIsNone(answer["trace"]["intent_model"])


def tiny_rows(count=30):
    """A separable toy file: `count` questions in six families, each family one label."""
    families = [("where is thing{n} defined", "direct_show"), ("show me file{n}", "direct_show"),
                ("who changed thing{n}", "direct_history"), ("when was file{n} added", "direct_history"),
                ("how does thing{n} work", "needs_model"), ("why is file{n} slow", "needs_model")]
    rows = ["question\tlabel\tsource\tfamily"]
    for n in range(count):
        template, label = families[n % len(families)]
        rows.append(f"{template.format(n=n)}\t{label}\ttemplate\t{template}")
    return "\n".join(rows) + "\n"


def run(module, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = module.main([str(a) for a in args])
    return code, out.getvalue()


class TrainingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.data = self.dir / "tiny.tsv"
        self.data.write_text(tiny_rows(), encoding="utf-8")

    def train(self, name="head.json", *more):
        out = self.dir / name
        code, text = run(train_intent, "--data", self.data, "--out", out, "--embedding-model", "", "--epochs", 50, *more)
        self.assertEqual(code, 0, text)
        return out, text

    def test_it_writes_a_valid_artifact_from_a_thirty_row_file(self):
        out, text = self.train()
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual((data["format"], data["embedding_profile"], data["train_rows"], data["seed"], data["epochs"],
                          data["l2"]), (intent_model.FORMAT, LEXICAL, 30, 7, 50, 0.001))
        self.assertEqual((data["labels"], data["features"]), (list(intent_model.LABELS), intent_model.FEATURES))
        self.assertEqual((len(data["weights"]), {len(row) for row in data["weights"]}, len(data["bias"])), (3, {WIDTH}, 3))
        for value in [x for row in data["weights"] for x in row] + data["bias"]:
            self.assertEqual(value, round(value, 6))
        self.assertIn("optimistic", data["template_holdout"]["note"])
        self.assertGreater(data["template_holdout"]["rows"], 0)
        self.assertIn("OPTIMISTIC", text)
        head = intent_model.load_path(out)
        self.assertIsNotNone(head)
        self.assertEqual(head.profile, LEXICAL)
        self.assertEqual(head.predict([0.0] * WIDTH)[0] in intent_model.LABELS, True)

    def test_the_same_data_and_seed_give_the_same_weights(self):
        first, _ = self.train("a.json")
        second, _ = self.train("b.json")
        a, b = json.loads(first.read_text(encoding="utf-8")), json.loads(second.read_text(encoding="utf-8"))
        a.pop("trained_at"), b.pop("trained_at")  # the clock is the one thing that differs
        self.assertEqual(a, b)
        other, _ = self.train("c.json", "--seed", 8)
        self.assertEqual(json.loads(other.read_text(encoding="utf-8"))["seed"], 8)

    def test_a_template_family_never_lands_on_both_sides_of_the_split(self):
        rows = train_intent.read_rows(self.data)
        train, held = train_intent.split_by_family(rows, 0.2, 7)
        self.assertTrue(held)
        self.assertEqual(sorted(train + held), list(range(len(rows))))
        self.assertEqual({rows[i]["family"] for i in train} & {rows[i]["family"] for i in held}, set())
        self.assertEqual(train_intent.split_by_family(rows, 0.2, 7), (train, held))  # same seed, same split
        for label in intent_model.LABELS:  # every label is still learned from and still tested
            self.assertTrue(any(rows[i]["label"] == label for i in train))
        self.assertEqual(train_intent.split_by_family(rows, 0, 7), (list(range(len(rows))), []))

    def test_a_row_split_would_have_leaked_so_the_family_split_is_what_protects_us(self):
        rows = train_intent.read_rows(self.data)
        _, held = train_intent.split_by_family(rows, 0.2, 7)
        held_families = {rows[i]["family"] for i in held}
        self.assertTrue(all(row["family"] not in held_families for i, row in enumerate(rows) if i not in held))

    def test_the_trainer_fits_a_separable_set(self):
        rows = train_intent.read_rows(self.data)
        settings_ = Settings("sqlite://", SECRET, embedding_model="")
        x = train_intent.featurize(rows, settings_)
        y = np.array([intent_model.LABELS.index(row["label"]) for row in rows])
        weights, bias = train_intent.fit(x, y, 400, 0.001, 7)
        guess = train_intent.predict(x, weights, bias)
        self.assertGreaterEqual(sum(g == row["label"] for g, row in zip(guess, rows)) / len(rows), 0.9)

    def test_a_model_that_cannot_load_is_reported_with_the_way_out(self):
        with patch("app.rag.embed_many", side_effect=OSError("offline")):
            code, text = run(train_intent, "--data", self.data, "--out", self.dir / "x.json",
                             "--embedding-model", "some/model")
        self.assertEqual(code, 2)
        self.assertIn('--embedding-model ""', text)
        self.assertFalse((self.dir / "x.json").exists())

    def test_a_bad_label_or_a_tiny_file_is_refused(self):
        self.data.write_text("question\tlabel\nwhere is x\tdirect_shw\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            train_intent.read_rows(self.data)
        self.data.write_text("question\tlabel\nwhere is x\tdirect_show\n", encoding="utf-8")
        code, text = run(train_intent, "--data", self.data, "--out", self.dir / "y.json", "--embedding-model", "")
        self.assertEqual(code, 2)
        self.assertFalse((self.dir / "y.json").exists())


class EvaluationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_the_header_only_owner_file_says_there_is_not_enough_data(self):
        owner = BACKEND / "data" / "intents" / "owner.tsv"
        code, text = run(eval_intent, "--file", owner)
        self.assertEqual(code, 0)
        self.assertIn("NOT ENOUGH OWNER DATA (n=0, need 50)", text)
        self.assertNotIn("macro-F1", text)

    def test_the_shipped_owner_file_has_instructions_and_no_questions(self):
        lines = (BACKEND / "data" / "intents" / "owner.tsv").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("# Held-out questions written by the project owner"))
        self.assertEqual([line for line in lines if line.strip() and not line.startswith("#")], ["question\tlabel"])
        self.assertEqual(eval_intent.read_rows(BACKEND / "data" / "intents" / "owner.tsv"), ([], 0))

    def test_forty_nine_questions_are_still_not_enough(self):
        path = self.dir / "few.tsv"
        path.write_text("question\tlabel\n" + "".join(f"where is thing{n}\tdirect_show\n" for n in range(49)), encoding="utf-8")
        code, text = run(eval_intent, "--file", path)
        self.assertEqual(code, 0)
        self.assertIn("NOT ENOUGH OWNER DATA (n=49, need 50)", text)
        self.assertNotIn("false-skip", text)

    def test_a_long_enough_file_prints_rules_head_and_veto_with_the_sample_size(self):
        data = self.dir / "train.tsv"
        data.write_text(tiny_rows(60), encoding="utf-8")
        head = self.dir / "head.json"
        self.assertEqual(run(train_intent, "--data", data, "--out", head, "--embedding-model", "", "--epochs", 100)[0], 0)
        code, text = run(eval_intent, "--file", data, "--artifact", head, "--embedding-model", "", "--threshold", 0.8)
        self.assertEqual(code, 0, text)
        for expected in ("rows: 60", "rules", "head alone", "veto (rules + head)", "macro-F1", "false-skip", "CAUTION",
                         "model calls added by the veto", "Sample size is 60"):
            self.assertIn(expected, text)
        self.assertNotIn("NOT ENOUGH", text)

    def test_the_embedding_model_must_match_the_artifact(self):
        data = self.dir / "train.tsv"
        data.write_text(tiny_rows(60), encoding="utf-8")
        head = write_head(self.dir / "head.json", profile=LEXICAL)
        with patch("app.rag.embed_many") as embed:
            code, text = run(eval_intent, "--file", data, "--artifact", head, "--embedding-model", "some/model")
        self.assertEqual(code, 2)
        self.assertIn("trained on lexical-v6", text)
        embed.assert_not_called()
        code, text = run(eval_intent, "--file", data, "--artifact", self.dir / "none.json", "--embedding-model", "")
        self.assertEqual(code, 2)
        self.assertIn("No usable intent head", text)


class TrainingDataTest(unittest.TestCase):
    def setUp(self):
        self.path = BACKEND / "data" / "intents" / "train.tsv"
        self.rows = train_intent.read_rows(self.path)

    def test_the_file_has_three_labels_known_sources_and_a_provenance_note(self):
        self.assertEqual({row["label"] for row in self.rows}, set(intent_model.LABELS))
        self.assertEqual({row["source"] for row in self.rows}, {"template", "rules_file", "eval_seed"})
        for label in intent_model.LABELS:
            self.assertGreaterEqual(sum(row["label"] == label for row in self.rows), 50)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("None of this is human ground truth", text)
        self.assertIn("synthetic-data result", text)

    def test_every_intent_has_at_least_fifteen_templates_and_no_question_repeats(self):
        for intent, templates in make_intent_data.TEMPLATES.items():
            self.assertGreaterEqual(len(templates), 15, intent)
            self.assertEqual(len(set(templates)), len(templates))
        keys = [row["question"].lower().rstrip("?").strip() for row in self.rows]
        self.assertEqual(len(keys), len(set(keys)))

    def test_template_labels_come_from_the_template_and_every_row_has_a_family(self):
        by_intent = {"show": "direct_show", "history": "direct_history", "explain": "needs_model", "overview": "needs_model"}
        for row in self.rows:
            self.assertTrue(row["family"])
            if row["source"] == "template":
                self.assertEqual(by_intent[row["family"].split(":", 1)[0]], row["label"], row)

    def test_the_rules_file_and_eval_questions_are_included_with_their_labels(self):
        by_question = {row["question"]: row for row in self.rows}
        self.assertEqual(by_question["Who calls parseConfig?"]["label"], "needs_model")
        self.assertEqual(by_question["Who changed the scheduler?"]["source"], "rules_file")
        self.assertEqual(by_question["Where is bundle adjustment implemented?"]["label"], "direct_show")
        self.assertEqual(by_question["Who contributed to face recognition and when?"]["source"], "eval_seed")

    def test_no_training_question_is_in_the_owner_file(self):
        owner, _ = eval_intent.read_rows(BACKEND / "data" / "intents" / "owner.tsv")
        trained = {row["question"].lower() for row in self.rows}
        self.assertEqual([q for q, _ in owner if q.lower() in trained], [])


if __name__ == "__main__":
    unittest.main()
