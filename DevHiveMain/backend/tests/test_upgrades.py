import os
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
import httpx

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from app import explain_runs as engine, llm, providers, rag
from app.config import Settings
from app.main import create_app
from app.router import Plan
import test_insights as base

SECRET = base.SECRET
GROQ_KEY = "gsk_shared_workspace_key_1234567890abcdef"
NVIDIA_KEY = "nvapi-abcdefghijklmnopqrstuvwxyz123456"


def ok_reply(text="This function scales input values by two [S1]."):
    return httpx.Response(200, request=httpx.Request("POST", providers.GROQ_URL),
                          json={"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 200}})


class AnswerStyleAndHistoryTest(base.InsightBase):
    @contextmanager
    def app_with_groq(self):
        for bucket in providers.BUCKETS.values():
            bucket.clear()
        app = create_app(Settings(self.db_url, SECRET, groq_api_key=GROQ_KEY, groq_tpm=60000))
        try:
            with TestClient(app) as client:
                yield client
        finally:
            app.state.engine.dispose()

    def test_styles_select_distinct_prompts_and_general_allows_uncited_and_skips_no_ai(self):
        sent = []

        def post(url, **kwargs):
            sent.append(kwargs["json"]["messages"])
            user_prompt = kwargs["json"]["messages"][1]["content"]
            if "explain concepts" in kwargs["json"]["messages"][0]["content"].lower():
                return ok_reply("A detector generally scans edges and transforms image contrast.")
            return ok_reply("It detects faces smoothly [S1].")

        with self.app_with_groq() as client, patch("app.providers.httpx.post", side_effect=post):
            explain_res = client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                      json={"branch": "main", "message": "How does detectFaces work?", "depth": "medium", "style": "explain"})
            structured_res = client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                         json={"branch": "main", "message": "How does detectFaces work?", "depth": "medium", "style": "structured"})
            # "where is X" at low depth normally skips AI, but style="general" routes to the LLM.
            general_res = client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                      json={"branch": "main", "message": "Where is detectFaces and how does edge detection work in general?",
                                            "depth": "low", "style": "general"})

        self.assertEqual(explain_res.status_code, 200)
        self.assertEqual(structured_res.status_code, 200)
        self.assertEqual(general_res.status_code, 200)
        self.assertEqual(general_res.json()["llm_status"], "ok")
        self.assertEqual(general_res.json()["retrieval"]["routed"], "ai")
        self.assertIn("natural, well-structured Markdown prose", sent[0][0]["content"])
        self.assertIn("**What it does**", sent[1][0]["content"])
        self.assertIn("general software engineering knowledge", sent[2][0]["content"])

    def test_conversation_history_is_forwarded_and_bypasses_stale_cache(self):
        sent = []

        def post(url, **kwargs):
            sent.append(kwargs["json"]["messages"][1]["content"])
            return ok_reply("Following up on the earlier answer [S1].")

        with self.app_with_groq() as client, patch("app.providers.httpx.post", side_effect=post):
            first = client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                json={"branch": "main", "message": "How does detectFaces work?", "depth": "low"})
            followup = client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                   json={"branch": "main", "message": "How does detectFaces work?", "depth": "low",
                                         "history": [{"question": "How does detectFaces work?", "answer": "Previous summary"}]})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(followup.status_code, 200)
        self.assertEqual(len(sent), 2)
        self.assertIn("Recent conversation (context only):", sent[1])
        self.assertIn("Previous summary", sent[1])


class DeepestHardeningUnitTest(unittest.TestCase):
    def test_parse_sections_handles_preamble_and_bold_headings(self):
        text = (
            "Let me examine each file carefully.\n\n"
            "**core/engine.py**\n"
            "**Provides** - Runs the core loop [S1].\n\n"
            "- **api/routes.py**:\n"
            "**Provides** - Exposes FastAPI endpoints [S2].\n"
        )
        sections = engine.parse_sections(text, ["core/engine.py", "api/routes.py"])
        self.assertEqual(set(sections), {"core/engine.py", "api/routes.py"})
        self.assertIn("Runs the core loop", sections["core/engine.py"])
        self.assertIn("Exposes FastAPI endpoints", sections["api/routes.py"])

    def test_run_files_part_stops_followups_on_rate_limit(self):
        ctx = engine.RunContext(
            "run-1", "question", "How does it work?", "", [],
            {
                "a.py": engine.StepFile("a.py", "S1", "root", 10, "seed", "matches"),
                "b.py": engine.StepFile("b.py", "S2", "root", 10, "seed", "matches"),
                "c.py": engine.StepFile("c.py", "S3", "root", 10, "seed", "matches"),
            },
        )
        spec = engine.PartSpec(1, 1, "files", 0, "root", "root",
                               [{"path": "a.py", "start": 1, "end": 10},
                                {"path": "b.py", "start": 1, "end": 10},
                                {"path": "c.py", "start": 1, "end": 10}])

        class FakeReader:
            def block(self, label, path, start, end, part):
                return f"=== [{label}] {path} ==="

        calls = []

        class FakePlan:
            last_provider = "groq"
            last_empty = False
            usage = {}

            def ask(self, *args):
                calls.append(args)
                if len(calls) == 1:
                    return "## a.py\n**Provides** - Does a [S1].", "ok"
                return None, "rate_limited"

        out = engine.run_files_part(FakePlan(), ctx, FakeReader(), spec)
        self.assertEqual(out.status, "ok")
        self.assertEqual(list(out.notes), ["a.py"])
        # Stopped after the first rate-limited follow-up instead of firing another for c.py
        self.assertEqual(len(calls), 2)


class DynamicEmbeddingAndNvidiaTest(unittest.TestCase):
    def setUp(self):
        for bucket in providers.BUCKETS.values():
            bucket.clear()

    def test_embedding_profile_and_dynamic_dim(self):
        base_s = Settings("sqlite://", SECRET, embedding_model="sentence-transformers/all-MiniLM-L6-v2")
        mrl_s = Settings("sqlite://", SECRET, embedding_model="jinaai/jina-code-embeddings-0.5b", embedding_dim=768)
        self.assertEqual(rag.embedding_profile(base_s), "semantic-v6:sentence-transformers/all-MiniLM-L6-v2")
        self.assertEqual(rag.embedding_profile(mrl_s), "semantic-v6:jinaai/jina-code-embeddings-0.5b:768")
        self.assertEqual(rag.embedding_dim(mrl_s), 768)

        class Fake768:
            def encode(self, bodies, normalize_embeddings=True):
                return [[0.1] * 768 for _ in bodies]

        with patch("app.rag._model", return_value=Fake768()):
            vecs = rag.embed_many(["def f(): pass"], mrl_s)
        self.assertEqual(len(vecs[0]), 768)

    def test_nvidia_provider_validation_payload_think_strip_and_routing(self):
        self.assertTrue(providers.NVIDIA.valid_key(NVIDIA_KEY))
        self.assertFalse(providers.NVIDIA.valid_key(GROQ_KEY))
        payload = providers.NVIDIA.payload("nvidia/nemotron-3-ultra-550b-a55b", "sys", "usr", 800, "high")
        self.assertEqual(payload["max_tokens"], 800)
        self.assertNotIn("reasoning_format", payload)

        settings = Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY, nvidia_api_key=NVIDIA_KEY)
        plan = Plan(SimpleNamespace(get=lambda *a: None), settings, SimpleNamespace(id="u1"))
        self.assertEqual([r.provider.name for r in plan.routes("map")], ["nvidia", "groq"])
        self.assertEqual([r.provider.name for r in plan.routes("answer_low")], ["groq", "nvidia"])

        resp = httpx.Response(
            200, request=httpx.Request("POST", providers.NVIDIA_URL),
            json={"choices": [{"message": {"content": "<think>internal thoughts</think>Clear answer [S1]."}}],
                  "usage": {"total_tokens": 120}},
        )
        with patch("app.providers.httpx.post", return_value=resp):
            text, status, tokens = providers.call(providers.NVIDIA, NVIDIA_KEY, settings, "s", "p", 300, "low")
        self.assertEqual((text, status, tokens), ("Clear answer [S1].", "ok", 120))


if __name__ == "__main__":
    unittest.main()
