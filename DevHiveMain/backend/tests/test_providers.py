import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch
import httpx

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi.testclient import TestClient
from sqlalchemy import select
from app import providers
from app.config import Settings
from app.main import create_app
from app.models import BranchSnapshot, LLMCredential, UserLLMCredential
from app.router import Plan
from app.security import token_cipher
import test_insights as base

SECRET = base.SECRET
GROQ_KEY = "gsk_shared_workspace_key_1234567890abcdef"
GEMINI_KEY = "AIza" + "a1B2c3D4e5" * 3 + "xyz12"


def reply(text="It detects faces [S1]."):
    return httpx.Response(200, request=httpx.Request("POST", providers.GROQ_URL),
                          json={"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 321}})


class NoCredentials:
    def get(self, model, key):
        return None


class Person:
    id = "person"


class ProviderUnitTest(unittest.TestCase):
    def setUp(self):
        for bucket in providers.BUCKETS.values():
            bucket.clear()

    def test_each_provider_has_its_own_token_window(self):
        groq, gemini = providers.BUCKETS["groq"], providers.BUCKETS["gemini"]
        self.assertTrue(groq.reserve(900, 1000))
        self.assertFalse(groq.reserve(900, 1000, max_wait=0))
        self.assertTrue(gemini.reserve(900, 1000))  # Gemini is untouched by Groq's spending

    def test_request_per_minute_and_per_day_limits(self):
        bucket = providers.Bucket()
        self.assertTrue(bucket.reserve(1, 1000, rpm=2, max_wait=0))
        self.assertTrue(bucket.reserve(1, 1000, rpm=2, max_wait=0))
        self.assertFalse(bucket.reserve(1, 1000, rpm=2, max_wait=0))
        daily = providers.Bucket()
        self.assertTrue(daily.reserve(1, 1000, rpd=1, max_wait=0))
        self.assertFalse(daily.reserve(1, 1000, rpd=1, max_wait=30))  # a spent day never waits

    def test_reasoning_options_only_go_to_models_that_take_them(self):
        main = providers.GROQ.payload("openai/gpt-oss-120b", "s", "p", 800, "medium")
        self.assertEqual((main["reasoning_effort"], main["reasoning_format"]), ("medium", "hidden"))
        self.assertNotIn("reasoning_effort", providers.GROQ.payload("llama-3.1-8b-instant", "s", "p", 100, "low"))
        gemini = providers.GEMINI.payload("gemini-2.5-flash", "s", "p", 800, "high")
        self.assertEqual((gemini["reasoning_effort"], gemini["max_tokens"]), ("high", 800))
        self.assertNotIn("max_completion_tokens", gemini)
        self.assertNotIn("reasoning_effort", providers.GEMINI.payload("gemini-2.5-flash-lite", "s", "p", 100, "low"))

    def test_key_shapes(self):
        self.assertTrue(providers.GROQ.valid_key(GROQ_KEY))
        self.assertFalse(providers.GROQ.valid_key(GEMINI_KEY))
        self.assertTrue(providers.GEMINI.valid_key(GEMINI_KEY))
        self.assertFalse(providers.GEMINI.valid_key("AIza bad key"))

    def test_routes_follow_the_task_and_only_use_providers_with_a_key(self):
        both = Plan(NoCredentials(), Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY, gemini_api_key=GEMINI_KEY), Person())
        self.assertEqual([r.provider.name for r in both.routes("answer_low")], ["groq", "gemini"])
        self.assertEqual([r.provider.name for r in both.routes("answer_high")], ["gemini", "groq"])
        self.assertEqual([r.tier for r in both.routes("classify")], ["fast", "fast"])
        only_groq = Plan(NoCredentials(), Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY), Person())
        self.assertEqual([r.provider.name for r in only_groq.routes("answer_high")], ["groq"])
        self.assertFalse(Plan(NoCredentials(), Settings("sqlite://", SECRET), Person()).configured())

    def test_evidence_is_sized_to_the_provider_that_answers_first(self):
        settings = Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY, gemini_api_key=GEMINI_KEY,
                            groq_tpm=7000, gemini_tpm=250000)
        plan = Plan(NoCredentials(), settings, Person())
        self.assertEqual(plan.budget_tpm("answer_low"), 7000)
        self.assertEqual(plan.budget_tpm("answer_high"), 250000)
        self.assertEqual(Plan(NoCredentials(), Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY, groq_tpm=7000),
                              Person()).budget_tpm("answer_high"), 7000)


class ExplainProviderTest(unittest.TestCase):
    """The pieces the explain runs lean on: empty replies, reasoning headroom, the day's request count."""

    def setUp(self):
        for bucket in providers.BUCKETS.values():
            bucket.clear()
        self.settings = Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY, gemini_api_key=GEMINI_KEY)

    def call(self, provider, key, body, **kwargs):
        sent = []

        def post(url, **options):
            sent.append(options["json"])
            return httpx.Response(200, request=httpx.Request("POST", url), json=body)

        with patch("app.providers.httpx.post", side_effect=post):
            return providers.call(provider, key, self.settings, "system", "prompt", 400, "low", 2, **kwargs), sent

    def test_an_empty_reply_is_its_own_status_and_keeps_the_tokens_it_used(self):
        used, sent = self.call(providers.GROQ, GROQ_KEY, {"choices": [{"finish_reason": "length", "message": {"content": ""}}],
                                                         "usage": {"total_tokens": 650}})
        self.assertEqual(used, (None, "empty", 650))
        nothing, _ = self.call(providers.GEMINI, GEMINI_KEY, {"choices": [{"message": {"content": "  \n"}}]})
        self.assertEqual(nothing, (None, "empty", 0))  # no usage reported, nothing counted
        garbled, _ = self.call(providers.GROQ, GROQ_KEY, {"choices": [{"message": {"content": 7}}]})
        self.assertEqual(garbled, (None, "unavailable", 0))

    def test_a_plan_records_the_tokens_of_an_empty_reply_and_tries_the_next_route(self):
        replies = iter([{"choices": [{"message": {"content": ""}}], "usage": {"total_tokens": 500}},
                        {"choices": [{"message": {"content": "Done [S1]."}}], "usage": {"total_tokens": 90}}])

        def post(url, **options):
            return httpx.Response(200, request=httpx.Request("POST", url), json=next(replies))

        plan = Plan(NoCredentials(), self.settings, Person())
        with patch("app.providers.httpx.post", side_effect=post):
            self.assertEqual(plan.ask("answer_low", "s", "p", 100, "low", 2), ("Done [S1].", "ok"))  # groq empty, gemini answers
        self.assertTrue(plan.last_empty)
        self.assertEqual(plan.usage, {"groq": {"tokens": 500, "calls": 1}, "gemini": {"tokens": 90, "calls": 1}})

    def test_headroom_is_off_unless_asked_for_so_existing_payloads_do_not_change(self):
        groq = providers.GROQ.payload("openai/gpt-oss-120b", "s", "p", 800, "medium")
        self.assertEqual(groq["max_completion_tokens"], 800)
        _, sent = self.call(providers.GROQ, GROQ_KEY, {"choices": [{"message": {"content": "ok [S1]"}}]})
        self.assertEqual(sent[0]["max_completion_tokens"], 400)

    def test_headroom_adds_reasoning_room_by_provider_and_effort(self):
        for provider, model, key, effort, extra in (
                (providers.GEMINI, "gemini-2.5-flash", "max_tokens", "low", 1100),
                (providers.GEMINI, "gemini-2.5-flash", "max_tokens", "medium", 8300),
                (providers.GEMINI, "gemini-2.5-flash", "max_tokens", "high", 24700),
                (providers.GROQ, "openai/gpt-oss-120b", "max_completion_tokens", "low", 500),
                (providers.GROQ, "openai/gpt-oss-120b", "max_completion_tokens", "medium", 1500),
                (providers.GROQ, "openai/gpt-oss-120b", "max_completion_tokens", "high", 3000)):
            body = provider.payload(model, "s", "p", 600, effort, None, headroom=1)
            self.assertEqual(body[key], 600 + extra, (provider.name, effort))
        doubled = providers.GROQ.payload("openai/gpt-oss-120b", "s", "p", 600, "low", None, headroom=2)
        self.assertEqual(doubled["max_completion_tokens"], 600 + 1000)
        local = providers.OLLAMA.payload("m", "s", "p", 600, "high", 8192, headroom=1)
        self.assertEqual(local["options"]["num_predict"], 600)  # a local model reasons in the open

    def test_call_passes_headroom_on_and_counts_it_in_the_estimate(self):
        _, sent = self.call(providers.GROQ, GROQ_KEY, {"choices": [{"message": {"content": "ok [S1]"}}]}, headroom=1)
        self.assertEqual(sent[0]["max_completion_tokens"], 400 + 500)
        with_room = providers.estimate_tokens("system", "prompt", providers.completion_cap(providers.GROQ, 400, "low", 1))
        self.assertEqual(with_room, providers.estimate_tokens("system", "prompt", 400) + 500)

    def test_plan_ask_forwards_headroom(self):
        plan = Plan(NoCredentials(), Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY), Person())
        sent = []

        def post(url, **options):
            sent.append(options["json"]["max_completion_tokens"])
            return reply()

        with patch("app.providers.httpx.post", side_effect=post):
            plan.ask("answer_low", "s", "p", 300, "low", 2)
            plan.ask("answer_low", "s", "p", 300, "low", 2, headroom=1)
            plan.ask("answer_low", "s", "p", 300, "low", 2, headroom=2)
        self.assertEqual(sent, [300, 800, 1300])

    def test_the_day_quota_left_counts_down_and_unlimited_means_none(self):
        limited = Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY, gemini_api_key=GEMINI_KEY, groq_rpd=3, gemini_rpd=2)
        self.assertEqual(providers.day_quota_left(providers.GROQ, limited), 3)
        providers.BUCKETS["groq"].reserve(1, 1000, rpd=3, max_wait=0)
        self.assertEqual(providers.day_quota_left(providers.GROQ, limited), 2)
        self.assertIsNone(providers.day_quota_left(providers.GROQ, Settings("sqlite://", SECRET)))
        self.assertIsNone(providers.day_quota_left(providers.OLLAMA, limited))
        plan = Plan(NoCredentials(), limited, Person())
        self.assertEqual(plan.day_quota_left("answer_low"), 2)  # the roomiest route: groq 2, gemini 2
        providers.BUCKETS["gemini"].reserve(1, 1000, rpd=2, max_wait=0)
        providers.BUCKETS["gemini"].reserve(1, 1000, rpd=2, max_wait=0)
        providers.BUCKETS["groq"].reserve(1, 1000, rpd=3, max_wait=0)
        providers.BUCKETS["groq"].reserve(1, 1000, rpd=3, max_wait=0)
        self.assertEqual(plan.day_quota_left("answer_low"), 0)
        unlimited = Plan(NoCredentials(), Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY), Person())
        self.assertIsNone(unlimited.day_quota_left("answer_low"))

    def test_the_new_settings_have_safe_defaults_and_read_the_environment(self):
        fresh = Settings("sqlite://", SECRET)
        self.assertEqual((fresh.explain_worker, fresh.explain_threads, fresh.explain_max_files,
                          fresh.explain_question_files, fresh.explain_part_attempts), (False, 2, 300, 40, 4))
        with patch.dict(os.environ, {"DEVHIVE_SECRET": SECRET}, clear=False):
            for name in ("DEVHIVE_EXPLAIN_WORKER", "DEVHIVE_EXPLAIN_QUESTION_FILES"):
                os.environ.pop(name, None)
            self.assertTrue(Settings.from_env().explain_worker)  # on from the environment by default
            with patch.dict(os.environ, {"DEVHIVE_EXPLAIN_WORKER": "false", "DEVHIVE_EXPLAIN_QUESTION_FILES": "900",
                                         "DEVHIVE_LOCAL_TASKS": "map,reduce"}):
                loaded = Settings.from_env()
        self.assertFalse(loaded.explain_worker)
        self.assertEqual(loaded.explain_question_files, 150)  # capped
        self.assertEqual(loaded.local_tasks, ("map", "reduce"))  # reduce is a local task now


class KeyedBase(base.InsightBase):
    def setUp(self):
        for bucket in providers.BUCKETS.values():
            bucket.clear()
        super().setUp()

    @contextmanager
    def keyed(self, **extra):
        app = create_app(Settings(self.db_url, SECRET, groq_api_key=GROQ_KEY, gemini_api_key=GEMINI_KEY,
                                  groq_tpm=60000, **extra))
        try:
            with TestClient(app) as client:
                yield client
        finally:
            app.state.engine.dispose()

    def ask(self, client, message, depth="low", headers=None):
        response = client.post(f"/repositories/{self.repo_id}/chat", headers=headers or self.owner_headers,
                               json={"branch": "main", "message": message, "depth": depth})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()


class RoutingTest(KeyedBase):
    def test_low_goes_to_groq_and_high_to_gemini_with_matching_effort(self):
        sent = []

        def post(url, **kwargs):
            sent.append((url, kwargs))
            return reply()

        with self.keyed() as client, patch("app.providers.httpx.post", side_effect=post):
            low = self.ask(client, "How does detectFaces work?", "low")
            high = self.ask(client, "How does detectFaces work?", "high")
        # High first asks the small Groq model to suggest search terms, then Gemini answers.
        self.assertEqual([url for url, _ in sent], [providers.GROQ_URL, providers.GROQ_URL, providers.GEMINI_URL])
        self.assertEqual((low["llm_provider"], high["llm_provider"]), ("groq", "gemini"))
        groq_call, rewrite_call, gemini_call = sent[0][1], sent[1][1], sent[2][1]
        self.assertEqual(rewrite_call["json"]["model"], "llama-3.1-8b-instant")
        self.assertNotIn("reasoning_effort", rewrite_call["json"])
        self.assertEqual(groq_call["headers"]["Authorization"], f"Bearer {GROQ_KEY}")
        self.assertEqual(groq_call["json"]["reasoning_effort"], "low")
        self.assertEqual(gemini_call["headers"]["Authorization"], f"Bearer {GEMINI_KEY}")
        self.assertEqual(gemini_call["json"]["reasoning_effort"], "medium")
        self.assertEqual(gemini_call["json"]["model"], "gemini-2.5-flash")
        self.assertNotIn("reasoning_format", gemini_call["json"])
        self.assertNotIn("tools", gemini_call["json"])

    def test_a_busy_provider_hands_over_to_the_other(self):
        def groq_busy(url, **kwargs):
            if url == providers.GROQ_URL:
                return httpx.Response(429, request=httpx.Request("POST", url))
            return reply()

        def gemini_down(url, **kwargs):
            if url == providers.GEMINI_URL:
                return httpx.Response(500, request=httpx.Request("POST", url))
            return reply()

        with self.keyed() as client:
            with patch("app.providers.httpx.post", side_effect=groq_busy):
                answer = self.ask(client, "How does detectFaces work?", "low")
            self.assertEqual((answer["llm_status"], answer["llm_provider"]), ("ok", "gemini"))
            with patch("app.providers.httpx.post", side_effect=gemini_down):
                answer = self.ask(client, "How does detectFaces work?", "high")
            self.assertEqual((answer["llm_status"], answer["llm_provider"]), ("ok", "groq"))

    def test_both_providers_failing_still_returns_the_extractive_answer(self):
        busy = lambda url, **kwargs: httpx.Response(429, request=httpx.Request("POST", url))  # noqa: E731
        with self.keyed() as client, patch("app.providers.httpx.post", side_effect=busy):
            answer = self.ask(client, "How does detectFaces work?", "low")
        self.assertEqual(answer["llm_status"], "rate_limited")
        self.assertIn("src/detect.cpp", answer["answer"])

    def test_a_provider_that_echoes_its_key_is_discarded(self):
        def post(url, **kwargs):
            if url == providers.GEMINI_URL:
                return reply(f"The key is {GEMINI_KEY} [S1]")
            return reply()

        with self.keyed() as client, patch("app.providers.httpx.post", side_effect=post):
            answer = self.ask(client, "How does detectFaces work?", "high")
        self.assertNotIn(GEMINI_KEY, str(answer))
        self.assertEqual(answer["llm_provider"], "groq")

    def test_personal_gemini_key_is_saved_encrypted_and_used(self):
        rejected = self.client.put("/auth/llm/gemini", headers=self.owner_headers, json={"api_key": "AIza bad key"})
        self.assertEqual(rejected.status_code, 422)
        self.assertNotIn("AIza bad key", rejected.text)
        self.assertEqual(self.client.put("/auth/llm/other", headers=self.owner_headers,
                                         json={"api_key": GEMINI_KEY}).status_code, 404)
        saved = self.client.put("/auth/llm/gemini", headers=self.owner_headers, json={"api_key": GEMINI_KEY})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertNotIn(GEMINI_KEY, saved.text)
        states = {p["provider"]: p for p in self.client.get("/auth/ai", headers=self.owner_headers).json()["providers"]}
        self.assertEqual((states["gemini"]["configured"], states["groq"]["configured"]), (True, False))
        self.assertNotIn(GEMINI_KEY, str(states))
        with self.app.state.session_factory() as db:
            stored = db.get(LLMCredential, (self.owner["id"], "gemini"))
            self.assertNotIn(GEMINI_KEY, stored.key_ciphertext)
        with patch("app.providers.httpx.post", return_value=reply()) as post:
            answer = self.ask(self.client, "How does detectFaces work?", "high")
        self.assertEqual(answer["llm_provider"], "gemini")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], f"Bearer {GEMINI_KEY}")
        self.assertEqual(self.client.delete("/auth/llm/gemini", headers=self.owner_headers).status_code, 204)
        self.assertFalse(self.client.get("/auth/llm/gemini", headers=self.owner_headers).json()["configured"])

    def test_a_key_saved_before_providers_were_split_is_copied_at_start_and_used_then_replaced(self):
        old_key = "gsk_old_personal_key_1234567890abcdef"
        legacy = token_cipher(SECRET).encrypt(old_key.encode()).decode()
        with self.app.state.session_factory() as db:
            db.add(UserLLMCredential(user_id=self.owner["id"], provider="groq", key_ciphertext=legacy))
            db.commit()
            self.assertIsNone(db.get(LLMCredential, (self.owner["id"], "groq")))
        with self.keyed() as client:  # starting the app copies the old key into the new table
            self.assertTrue(client.get("/auth/llm/groq", headers=self.owner_headers).json()["configured"])
            with self.app.state.session_factory() as db:
                self.assertEqual(db.get(LLMCredential, (self.owner["id"], "groq")).key_ciphertext, legacy)
            with patch("app.providers.httpx.post", return_value=reply()) as post:
                answer = self.ask(client, "How does detectFaces work?", "low")
            self.assertEqual(answer["llm_status"], "ok")
            self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], f"Bearer {old_key}")  # not the workspace key
            newer = "gsk_replacement_personal_key_1234567890"
            self.assertEqual(client.put("/auth/llm/groq", headers=self.owner_headers, json={"api_key": newer}).status_code, 200)
        with self.app.state.session_factory() as db:
            self.assertIsNone(db.get(UserLLMCredential, self.owner["id"]))
            self.assertIsNotNone(db.get(LLMCredential, (self.owner["id"], "groq")))


class CacheAndUsageTest(KeyedBase):
    def project_id(self, client):
        return client.get("/projects", headers=self.owner_headers).json()[0]["id"]

    def test_a_repeated_question_is_answered_without_calling_a_provider(self):
        with self.keyed() as client, patch("app.providers.httpx.post", return_value=reply()) as post:
            first = self.ask(client, "How does detectFaces work?")
            again = self.ask(client, "  how DOES   detectFaces work? ")
            self.assertEqual(post.call_count, 1)
            self.assertEqual((first.get("cached"), again["cached"]), (None, True))
            self.assertEqual(again["answer"], first["answer"])
            self.assertEqual(again["retrieval"]["llm_calls"], 0)
            self.ask(client, "How does detectFaces work?", "medium")  # another depth is another answer
            self.ask(client, "Explain drawBoxes")
            self.assertEqual(post.call_count, 3)

    def test_a_new_commit_on_the_branch_invalidates_cached_answers(self):
        with self.keyed() as client, patch("app.providers.httpx.post", return_value=reply()) as post:
            self.ask(client, "How does detectFaces work?")
            with self.app.state.session_factory() as db:
                snapshot = db.execute(select(BranchSnapshot)).scalar_one()
                snapshot.head_sha = "d" * 40
                db.commit()
            self.ask(client, "How does detectFaces work?")
            self.assertEqual(post.call_count, 2)

    def test_answers_that_did_not_come_from_a_model_are_not_cached(self):
        busy = lambda url, **kwargs: httpx.Response(429, request=httpx.Request("POST", url))  # noqa: E731
        with self.keyed() as client:
            with patch("app.providers.httpx.post", side_effect=busy):
                self.assertEqual(self.ask(client, "How does detectFaces work?")["llm_status"], "rate_limited")
            with patch("app.providers.httpx.post", return_value=reply()) as post:
                answer = self.ask(client, "How does detectFaces work?")
            self.assertEqual((answer["llm_status"], post.call_count), ("ok", 1))

    def test_usage_is_counted_per_workspace_and_the_daily_cap_stops_further_calls(self):
        with self.keyed(workspace_daily_tokens=300) as client, patch("app.providers.httpx.post", return_value=reply()) as post:
            self.ask(client, "How does detectFaces work?")
            usage = client.get(f"/projects/{self.project_id(client)}/ai", headers=self.owner_headers).json()
            groq = next(row for row in usage["providers"] if row["provider"] == "groq")
            self.assertEqual((groq["tokens_today"], groq["calls_today"]), (321, 1))
            self.assertEqual((usage["tokens"], usage["daily_cap"]), (321, 300))
            capped = self.ask(client, "Explain drawBoxes")
            self.assertEqual(capped["llm_status"], "budget_reached")
            self.assertTrue(capped["answer"])  # still a useful extractive answer
            self.assertEqual(post.call_count, 1)

    def test_outsiders_cannot_read_workspace_usage(self):
        outsider, headers = self.register("outsider@example.com", "Outsider")
        project = self.client.get("/projects", headers=self.owner_headers).json()[0]["id"]
        self.assertEqual(self.client.get(f"/projects/{project}/ai", headers=headers).status_code, 404)


if __name__ == "__main__":
    unittest.main()
