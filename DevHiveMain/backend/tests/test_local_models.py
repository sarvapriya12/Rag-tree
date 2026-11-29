"""The optional local model (Ollama): routing, the wire format, the three provider hazards, health and fallbacks.

Nothing here touches a network: `httpx.post` is patched in `app.providers` and `httpx.get` in `app.local_models`.
The Ollama request and reply shapes are only checked against what this file (and scripts/fake_ollama.py) assume.
"""

import json
import logging
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import httpx

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app import health, local_models, providers, router, usage
from app.config import Settings
from app.database import Base
from app.main import create_app
from app.models import LLMUsage
from app.retrieval import EVIDENCE_FLOOR, resolve_profile
from app.router import ROUTES, Plan, routes_for

SECRET = "testing-secret-at-least-32-characters-long"
GROQ_KEY = "gsk_" + "x" * 30
GEMINI_KEY = "AIza" + "a1B2c3D4e5" * 3 + "xyz12"
LOCAL_URL = "http://127.0.0.1:11434"
CHAT_URL = LOCAL_URL + "/api/chat"
HEALTH_KEYS = {"enabled", "reachable", "model", "model_present", "fast_model_present", "tasks", "checked_at", "error"}
SYSTEM, PROMPT = "You answer briefly.", "What does the parser do?"


def settings(**extra) -> Settings:
    values = dict(ollama_model="fake-model", local_tasks=("summarize", "rewrite", "answer_low"), groq_api_key=GROQ_KEY)
    values.update(extra)
    return Settings("sqlite://", SECRET, **values)


def tags(*names: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("GET", LOCAL_URL + "/api/tags"),
                          json={"models": [{"name": n} for n in names]})


def local_reply(text="Local answer [S1].", **extra) -> httpx.Response:
    body = {"model": "fake-model", "message": {"role": "assistant", "content": text}, "done": True,
            "done_reason": "stop", "prompt_eval_count": 50, "eval_count": 20}
    body.update(extra)
    return httpx.Response(200, request=httpx.Request("POST", CHAT_URL), json=body)


def groq_reply(text="Groq answer [S1].") -> httpx.Response:
    return httpx.Response(200, request=httpx.Request("POST", providers.GROQ_URL),
                          json={"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 321}})


def raw_reply(status: int, content: bytes, url: str = CHAT_URL) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", url), content=content)


class NoCredentials:
    def get(self, model, key):
        return None


class RecordingDatabase:
    """Remembers every credential lookup (model, (user id, provider)) so a test can see what was asked for."""
    def __init__(self):
        self.lookups = []

    def get(self, model, key):
        self.lookups.append(key)
        return None


class Person:
    id = "person"


class LocalBase(unittest.TestCase):
    def setUp(self):
        for bucket in providers.BUCKETS.values():
            bucket.clear()
        local_models._cache.clear()
        self.addCleanup(local_models._cache.clear)

    def plan(self, **extra) -> Plan:
        return Plan(NoCredentials(), settings(**extra), Person())

    def ready(self, *names: str):
        """Patch the tags call so the host looks reachable with these models pulled."""
        patcher = patch("app.local_models.httpx.get", return_value=tags(*(names or ("fake-model",))))
        self.addCleanup(patcher.stop)
        return patcher.start()


class NothingChangesWithoutALocalModelTest(LocalBase):
    def test_no_new_setting_means_exactly_the_old_routes(self):
        with patch("app.local_models.httpx.get") as get, patch("app.providers.httpx.post") as post:
            for config in (Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY),
                           settings(ollama_model=""),                    # tasks named but no model
                           settings(local_tasks=()),                     # a model named but no task
                           settings(ollama_model="", local_tasks=())):
                for task in ROUTES:
                    self.assertEqual(routes_for(task, config), ROUTES[task], (task, config.local_tasks))
                report = local_models.health(config)
                self.assertFalse(report["enabled"])
                self.assertEqual(set(report), HEALTH_KEYS)
                self.assertIsNone(report["checked_at"])
                self.assertIsNone(report["error"])
            get.assert_not_called()
            post.assert_not_called()

    def test_plan_is_the_same_as_before(self):
        keyed = Settings("sqlite://", SECRET, groq_api_key=GROQ_KEY, gemini_api_key=GEMINI_KEY, groq_tpm=7000, gemini_tpm=250000)
        plan = Plan(NoCredentials(), keyed, Person())
        self.assertEqual([r.provider.name for r in plan.routes("answer_low")], ["groq", "gemini"])
        self.assertEqual([r.provider.name for r in plan.routes("summarize")], ["gemini", "groq"])
        self.assertEqual(plan.budget_tpm("answer_low"), 7000)
        self.assertTrue(plan.configured())
        self.assertFalse(Plan(NoCredentials(), Settings("sqlite://", SECRET), Person()).configured())
        # With a local model named but nothing running, nothing is configured either.
        with patch("app.local_models.httpx.get", side_effect=httpx.ConnectError("down")):
            self.assertFalse(Plan(NoCredentials(), settings(groq_api_key=""), Person()).configured())

    def test_ollama_does_not_become_a_provider_that_takes_personal_keys(self):
        self.assertEqual(set(providers.PROVIDERS), {"groq", "gemini", "nvidia"})
        self.assertEqual(set(providers.ALL_PROVIDERS), {"groq", "gemini", "nvidia", "ollama"})

        self.assertIn("ollama", providers.BUCKETS)


class RoutingTest(LocalBase):
    def test_a_ready_local_model_goes_first_and_remote_providers_follow(self):
        self.ready()
        plan = self.plan(gemini_api_key=GEMINI_KEY)
        routes = plan.routes("summarize")
        self.assertEqual([r.provider.name for r in routes], ["ollama", "gemini", "groq"])
        self.assertEqual((routes[0].tier, routes[0].origin), ("main", "local"))
        self.assertEqual([r.provider.name for r in plan.routes("answer_low")], ["ollama", "groq", "gemini"])
        # A task that was not handed to the local model is untouched.
        self.assertEqual([r.provider.name for r in plan.routes("answer_high")], ["gemini", "groq"])
        self.assertEqual(routes_for("answer_high", plan.settings), ROUTES["answer_high"])

    def test_rewrite_uses_the_fast_tier_and_its_own_model(self):
        self.ready("fake-model", "tiny-model")
        plan = self.plan(ollama_fast_model="tiny-model")
        first = plan.routes("rewrite")[0]
        self.assertEqual((first.provider.name, first.tier), ("ollama", "fast"))
        self.assertEqual(first.provider.model(plan.settings, "fast"), "tiny-model")
        self.assertEqual(first.provider.model(plan.settings, "main"), "fake-model")
        self.assertEqual(providers.OLLAMA.model(settings(), "fast"), "fake-model")  # no fast model set: the main one

    def test_a_missing_fast_model_skips_only_the_fast_tier(self):
        self.ready("fake-model")
        plan = self.plan(ollama_fast_model="tiny-model")
        self.assertEqual(local_models.health(plan.settings)["fast_model_present"], False)
        self.assertEqual([r.provider.name for r in plan.routes("rewrite")], ["groq"])
        self.assertEqual(plan.routes("summarize")[0].provider.name, "ollama")

    def test_a_local_only_installation_is_configured(self):
        self.ready()
        plan = self.plan(groq_api_key="")
        self.assertTrue(plan.configured())
        self.assertEqual([r.provider.name for r in plan.routes("summarize")], ["ollama"])


class WireTest(LocalBase):
    def test_the_local_call_has_no_authorization_and_leaks_no_remote_key(self):
        """Hazard (c), end to end: with a Gemini key and a Groq key in the settings, neither reaches the local URL."""
        self.ready()
        plan = self.plan(gemini_api_key=GEMINI_KEY)
        with patch("app.providers.httpx.post", return_value=local_reply()) as post:
            text, status = plan.ask("summarize", SYSTEM, PROMPT, 200, "low", 5)
        self.assertEqual((text, status, plan.last_provider), ("Local answer [S1].", "ok", "ollama"))
        self.assertEqual(post.call_count, 1)
        args, kwargs = post.call_args
        self.assertEqual(args[0], CHAT_URL)
        self.assertEqual({k.lower() for k in kwargs["headers"]}, {"content-type"})
        sent = json.dumps(kwargs["headers"]) + json.dumps(kwargs["json"]) + repr(args)
        for secret in (GEMINI_KEY, GROQ_KEY, "Bearer", providers.LOCAL_KEY):
            self.assertNotIn(secret, sent, secret)
        body = kwargs["json"]
        self.assertEqual(set(body), {"model", "messages", "stream", "keep_alive", "options"})
        self.assertEqual((body["model"], body["stream"], body["keep_alive"]), ("fake-model", False, "10m"))
        self.assertEqual(body["options"], {"num_ctx": 8192, "num_predict": 200, "temperature": 0.2})
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertFalse(kwargs["follow_redirects"])

    def test_the_local_key_lookup_never_touches_the_database_or_the_settings_keys(self):
        self.ready()
        db = RecordingDatabase()
        plan = Plan(db, settings(gemini_api_key=GEMINI_KEY), Person())
        self.assertEqual(plan.key("ollama"), (providers.LOCAL_KEY, "local"))
        routes = plan.routes("summarize")
        self.assertEqual([(r.provider.name, r.key) for r in routes],
                         [("ollama", providers.LOCAL_KEY), ("gemini", GEMINI_KEY), ("groq", GROQ_KEY)])
        asked = sorted(k[1] for k in db.lookups if isinstance(k, tuple))  # (user id, provider) keys
        self.assertEqual(asked, ["gemini", "groq", "nvidia"])  # nobody asked for "ollama"
        with self.assertRaises(KeyError):
            router.resolve_key(NoCredentials(), settings(), Person(), "ollama")  # PROVIDERS has no ollama

    def test_timeouts_are_split_by_provider(self):
        local = providers.OLLAMA.request_timeout(settings(ollama_timeout=240))
        self.assertEqual((local.read, local.connect), (240, 1.0))
        remote = providers.GROQ.request_timeout(settings())
        self.assertEqual((remote.read, remote.connect), (60.0, 10.0))
        self.assertEqual(providers.GEMINI.request_timeout(settings()).connect, 10.0)
        self.ready()
        with patch("app.providers.httpx.post", return_value=local_reply()) as post:
            providers.call(providers.OLLAMA, providers.LOCAL_KEY, settings(ollama_timeout=240), SYSTEM, PROMPT, 50, "low", 2)
        self.assertEqual((post.call_args.kwargs["timeout"].read, post.call_args.kwargs["timeout"].connect), (240, 1.0))

    def test_endpoint_follows_the_setting_and_loses_a_trailing_slash(self):
        self.assertEqual(providers.OLLAMA.endpoint(settings(ollama_url="http://localhost:11500/")), "http://localhost:11500/api/chat")
        self.assertEqual(providers.GROQ.endpoint(settings(ollama_url="http://localhost:11500")), providers.GROQ_URL)

    def test_a_remote_url_is_refused_by_the_call_too(self):
        away = settings(ollama_url="http://10.0.0.5:11434")
        with patch("app.providers.httpx.post") as post:
            result = providers.call(providers.OLLAMA, providers.LOCAL_KEY, away, SYSTEM, PROMPT, 50, "low", 1)
        self.assertEqual(result, (None, "unavailable", 0))
        post.assert_not_called()

    def test_one_log_line_per_call_with_no_prompt_answer_or_key(self):
        with patch("app.providers.httpx.post", return_value=local_reply("Secret sentence about parsers [S1].")), \
                self.assertLogs("devhive.providers", level="INFO") as logs:
            providers.call(providers.OLLAMA, providers.LOCAL_KEY, settings(), SYSTEM, "a private question", 50, "low", 2)
        self.assertEqual(len(logs.output), 1)
        self.assertRegex(logs.output[0], r"call provider=ollama tier=main status=ok http=200 ms=\d+ estimate=\d+ used=70")
        for word in ("private", "Secret sentence", "answer briefly"):
            self.assertNotIn(word, logs.output[0])
        with patch("app.providers.httpx.post", side_effect=httpx.ConnectError("refused")), \
                self.assertLogs("devhive.providers", level="INFO") as logs:
            providers.call(providers.GROQ, GROQ_KEY, settings(), SYSTEM, PROMPT, 50, "low", 2)
        self.assertIn("status=unavailable http=ConnectError", logs.output[0])
        self.assertNotIn(GROQ_KEY, logs.output[0])


class ReplyParsingTest(LocalBase):
    def call(self, response, **kwargs):
        with patch("app.providers.httpx.post", return_value=response):
            return providers.call(providers.OLLAMA, providers.LOCAL_KEY, settings(), SYSTEM, PROMPT, 100, "low", 2, **kwargs)

    def test_content_and_tokens(self):
        self.assertEqual(self.call(local_reply("  Hello [S1].  ")), ("Hello [S1].", "ok", 70))

    def test_tokens_fall_back_to_the_estimate_when_the_counts_are_missing_or_wrong(self):
        estimate = providers.estimate_tokens(SYSTEM, PROMPT, 100)
        for extra in ({"prompt_eval_count": 0, "eval_count": 0}, {"prompt_eval_count": None, "eval_count": "x"}):
            self.assertEqual(self.call(local_reply(**extra)), ("Local answer [S1].", "ok", estimate))
        one_count = self.call(local_reply(prompt_eval_count=None))
        self.assertEqual(one_count, ("Local answer [S1].", "ok", 20))

    def test_cut_short_answer_drops_the_half_written_paragraph(self):
        full = "First paragraph [S1].\n\nSecond paragraph [S1].\n\nThird is half writ"
        text, status, tokens = self.call(local_reply(full, done_reason="length"))
        self.assertEqual((text, status, tokens), ("First paragraph [S1].\n\nSecond paragraph [S1].", "ok", 70))
        # Not cut short: the whole answer is kept.
        self.assertEqual(self.call(local_reply(full))[0], full)
        # Cut short with nothing to drop: kept as it is.
        self.assertEqual(self.call(local_reply("One paragraph only", done_reason="length"))[0], "One paragraph only")

    def test_malformed_replies_are_unavailable_and_never_raise(self):
        bad = [raw_reply(200, b"not json at all"), raw_reply(200, b"{}"), raw_reply(200, b"[]"), raw_reply(200, b"null"),
               raw_reply(200, b'{"message": null}'), raw_reply(200, b'{"message": {"role": "assistant"}}'),
               raw_reply(200, b'{"message": {"content": null}}'), raw_reply(200, b'{"message": {"content": 7}}'),
               raw_reply(200, b'{"error": "boom"}'),
               raw_reply(200, b'{"choices": [{"message": {"content": "wrong wire format"}}]}')]
        for response in bad:
            self.assertEqual(self.call(response), (None, "unavailable", 0), response.content)

    def test_a_reply_with_no_text_is_empty_and_keeps_the_tokens_it_reported(self):
        blank = raw_reply(200, b'{"message": {"content": "   "}, "prompt_eval_count": 50, "eval_count": 20}')
        self.assertEqual(self.call(blank), (None, "empty", 70))
        self.assertEqual(self.call(raw_reply(200, b'{"message": {"content": ""}}')), (None, "empty", 0))

    def test_a_model_that_is_not_pulled_and_other_http_errors(self):
        for status in (404, 500, 503):
            body = b'{"error": "model \\"fake-model\\" not found, try pulling it first"}'
            self.assertEqual(self.call(raw_reply(status, body)), (None, "unavailable", 0))
        self.assertEqual(self.call(raw_reply(429, b"{}")), (None, "rate_limited", 0))

    def test_a_key_shaped_string_in_a_local_answer_is_still_dropped(self):
        self.assertEqual(self.call(local_reply("The key is " + GROQ_KEY + " [S1]")), (None, "unavailable", 0))

    def test_no_http_status_error_is_marked_as_a_down_host(self):
        self.ready()
        local_models.health(settings())  # fill the cache
        self.call(raw_reply(500, b"{}"))
        self.assertTrue(local_models.health(settings())["reachable"])


class Bucket0TokensTest(LocalBase):
    """Hazard (a): a provider whose tokens-per-minute is 0 must not serialise calls or report 0 completion tokens."""

    def test_a_zero_limit_never_waits(self):
        bucket = providers.Bucket()
        self.assertTrue(bucket.reserve(5000, 0, max_wait=0))
        self.assertTrue(bucket.reserve(5000, 0, max_wait=0))
        self.assertTrue(bucket.reserve(5000, 0, 0, 0, max_wait=0))
        self.assertTrue(providers.Bucket().reserve(1, 100, max_wait=0))  # a real limit still limits
        limited = providers.Bucket()
        self.assertTrue(limited.reserve(90, 100, max_wait=0))
        self.assertFalse(limited.reserve(90, 100, max_wait=0))

    def test_two_local_calls_in_a_row_do_not_wait(self):
        self.ready()
        with patch("app.providers.httpx.post", return_value=local_reply()):
            first = providers.call(providers.OLLAMA, providers.LOCAL_KEY, settings(), SYSTEM, PROMPT, 100, "low", 20)
            started = time.monotonic()
            second = providers.call(providers.OLLAMA, providers.LOCAL_KEY, settings(), SYSTEM, PROMPT, 100, "low", 20)
            elapsed = time.monotonic() - started
        self.assertEqual((first[1], second[1]), ("ok", "ok"))
        self.assertLess(elapsed, 1.0)

    def test_the_evidence_budget_for_a_local_first_route_is_its_context_window(self):
        self.ready()
        plan = self.plan(ollama_ctx=8192)
        self.assertEqual(plan.routes("answer_low")[0].provider.name, "ollama")
        budget = plan.budget_tpm("answer_low")
        self.assertEqual(budget, 8192)
        profile = resolve_profile("low", budget)
        self.assertGreater(profile["completion_tokens"], 0)
        self.assertGreater(profile["evidence_chars"], EVIDENCE_FLOOR)
        # What a budget of 0 would have given (the bug): no completion tokens at all, evidence at the floor.
        broken = resolve_profile("low", 0)
        self.assertEqual((broken["completion_tokens"], broken["evidence_chars"]), (0, EVIDENCE_FLOOR))

    def test_budget_and_room_for_each_provider(self):
        config = settings(ollama_ctx=4096, groq_tpm=7000, gemini_tpm=250000)
        self.assertEqual(providers.token_budget(providers.OLLAMA, config), 4096)
        self.assertEqual(providers.token_budget(providers.GROQ, config), 7000)
        self.assertEqual(providers.token_budget(providers.GEMINI, config), 250000)
        no_limit = settings(groq_tpm=0)
        self.assertEqual(providers.token_budget(providers.GROQ, no_limit), 8000)
        self.assertEqual(providers.OLLAMA.limits(config), (0, 0, 0))
        # A fallback after a local route is trimmed to the fallback's own room, which is real for Groq.
        self.assertEqual(providers.prompt_room(providers.GROQ, config, "s", 500),
                         max(1500, int((int(7000 * 0.92) - 500 - 200) * providers.CHARS_PER_TOKEN) - 1))
        self.assertGreater(providers.prompt_room(providers.OLLAMA, config, "s", 500), 1500)

    def test_a_zero_tpm_groq_is_not_serialised_either(self):
        config = settings(groq_tpm=0)
        with patch("app.providers.httpx.post", return_value=groq_reply()):
            first = providers.call(providers.GROQ, GROQ_KEY, config, SYSTEM, PROMPT, 100, "low", 0)
            second = providers.call(providers.GROQ, GROQ_KEY, config, SYSTEM, PROMPT, 100, "low", 0)
        self.assertEqual((first[1], second[1]), ("ok", "ok"))


class EmptyKeyTest(LocalBase):
    """Hazard (b): an empty key must not discard an answer, and a local provider needs no key."""

    def call(self, provider, key, answer, config=None):
        reply = local_reply(answer) if provider.kind == "ollama" else groq_reply(answer)
        with patch("app.providers.httpx.post", return_value=reply):
            return providers.call(provider, key, config or settings(), SYSTEM, PROMPT, 100, "low", 2)

    def test_an_empty_key_does_not_throw_the_answer_away(self):
        text, status, _ = self.call(providers.GROQ, "", "It parses tokens [S1].")
        self.assertEqual((text, status), ("It parses tokens [S1].", "ok"))

    def test_a_provider_with_no_key_keeps_its_answer_even_if_it_says_the_sentinel(self):
        text, status, _ = self.call(providers.OLLAMA, providers.LOCAL_KEY, "It runs local to the process [S1].")
        self.assertEqual((text, status), ("It runs local to the process [S1].", "ok"))
        keyless = providers.Provider("other", "Other", "http://127.0.0.1:1/x", re.compile("x"), 0, 1, needs_key=False)
        with patch("app.providers.httpx.post", return_value=groq_reply("Fine [S1].")) as post:
            self.assertEqual(providers.call(keyless, "", settings(), SYSTEM, PROMPT, 50, "low", 1)[:2], ("Fine [S1].", "ok"))
        self.assertNotIn("Authorization", post.call_args.kwargs["headers"])

    def test_a_real_key_in_an_answer_is_still_refused(self):
        self.assertEqual(self.call(providers.GROQ, GROQ_KEY, "Here is " + GROQ_KEY)[:2], (None, "unavailable"))
        self.assertEqual(self.call(providers.GROQ, "short-key-123", "Here is short-key-123 [S1]")[:2], (None, "unavailable"))

    def test_the_router_keeps_a_keyless_route_and_returns_its_answer(self):
        self.ready()
        plan = self.plan(groq_api_key="")
        with patch("app.providers.httpx.post", return_value=local_reply("Parsed on this machine [S1].")):
            self.assertEqual(plan.ask("summarize", SYSTEM, PROMPT, 100, "low", 5), ("Parsed on this machine [S1].", "ok"))
        self.assertEqual(plan.last_provider, "ollama")
        self.assertEqual(plan.usage["ollama"], {"tokens": 70, "calls": 1})

    def test_a_provider_that_needs_no_key_stays_a_route_even_when_no_key_is_found(self):
        self.ready()
        plan = self.plan(groq_api_key="")
        real_key = plan.key
        plan.key = lambda name: (None, "none") if name == "ollama" else real_key(name)
        routes = plan.routes("summarize")
        self.assertEqual([(r.provider.name, r.key) for r in routes], [("ollama", "")])
        with patch("app.providers.httpx.post", return_value=local_reply()) as post:
            self.assertEqual(plan.ask("summarize", SYSTEM, PROMPT, 100, "low", 5), ("Local answer [S1].", "ok"))
        self.assertNotIn("Authorization", post.call_args.kwargs["headers"])

    def test_a_remote_route_with_an_empty_key_is_still_dropped_by_the_router(self):
        self.assertEqual(Plan(NoCredentials(), Settings("sqlite://", SECRET), Person()).routes("answer_low"), [])


class KeyResolutionTest(LocalBase):
    """Hazard (c): the key lookup must never hand the Gemini (or any remote) key to another provider."""

    def test_workspace_key_is_explicit_per_provider(self):
        config = settings(gemini_api_key=GEMINI_KEY)
        self.assertEqual(providers.GROQ.workspace_key(config), GROQ_KEY)
        self.assertEqual(providers.GEMINI.workspace_key(config), GEMINI_KEY)
        self.assertEqual(providers.OLLAMA.workspace_key(config), "")
        for name in ("ollama", "local", "mystery", ""):
            other = providers.Provider(name, "Other", "http://example.invalid", re.compile("x"), 0, 1)
            self.assertEqual(other.workspace_key(config), "", name)

    def test_a_workspace_with_no_groq_key_does_not_lend_gemini_to_groq_either(self):
        self.assertEqual(providers.GROQ.workspace_key(settings(groq_api_key="", gemini_api_key=GEMINI_KEY)), "")
        self.assertEqual(providers.GEMINI.workspace_key(settings(gemini_api_key="")), "")


class ServerDownTest(LocalBase):
    def test_a_down_server_falls_back_to_groq_and_is_skipped_afterwards(self):
        calls = []

        def post(url, **kwargs):
            calls.append(url)
            if url == CHAT_URL:
                raise httpx.ConnectError("connection refused")
            return groq_reply("Groq answered [S1].")

        with patch("app.local_models.httpx.get", return_value=tags("fake-model")) as get, \
                patch("app.providers.httpx.post", side_effect=post):
            plan = self.plan()
            self.assertEqual(plan.ask("summarize", SYSTEM, PROMPT, 100, "low", 5), ("Groq answered [S1].", "ok"))
            self.assertEqual(plan.last_provider, "groq")
            self.assertEqual(calls, [CHAT_URL, providers.GROQ_URL])
            self.assertNotIn("ollama", plan.usage)  # a failed local call costs nothing
            after = local_models.health(plan.settings)
            self.assertEqual((after["reachable"], after["error"]), (False, "ConnectError"))
            self.assertEqual(get.call_count, 1)  # no new probe: the failed call marked it down
            # The next question skips the local route altogether.
            self.assertEqual([r.provider.name for r in self.plan().routes("summarize")], ["groq"])
            self.assertEqual(self.plan().ask("summarize", SYSTEM, PROMPT, 100, "low", 5)[0], "Groq answered [S1].")
            self.assertEqual(calls, [CHAT_URL, providers.GROQ_URL, providers.GROQ_URL])
            self.assertEqual(get.call_count, 1)

    def test_it_is_probed_again_after_the_cache_runs_out(self):
        with patch("app.local_models.httpx.get", side_effect=[httpx.ConnectError("down"), tags("fake-model")]) as get:
            self.assertFalse(local_models.is_ready(settings()))
            self.assertFalse(local_models.is_ready(settings()))
            self.assertEqual(get.call_count, 1)
            later = time.monotonic() + local_models.CACHE_SECONDS + 1
            with patch("app.local_models.time.monotonic", return_value=later):
                self.assertTrue(local_models.is_ready(settings()))
            self.assertEqual(get.call_count, 2)

    def test_a_timeout_falls_back_and_marks_the_host_down(self):
        self.ready()

        def post(url, **kwargs):
            if url == CHAT_URL:
                raise httpx.ReadTimeout("too slow")
            return groq_reply()

        plan = self.plan()
        with patch("app.providers.httpx.post", side_effect=post):
            self.assertEqual(plan.ask("summarize", SYSTEM, PROMPT, 100, "low", 5)[1], "ok")
        self.assertEqual(local_models.health(plan.settings)["error"], "ReadTimeout")
        self.assertFalse(local_models.health(plan.settings)["reachable"])

    def test_local_only_and_down_reports_the_failure(self):
        self.ready()
        plan = self.plan(groq_api_key="")
        with patch("app.providers.httpx.post", side_effect=httpx.ConnectTimeout("no route")):
            self.assertEqual(plan.ask("summarize", SYSTEM, PROMPT, 100, "low", 5), (None, "unavailable"))

    def test_a_model_that_was_removed_after_the_check_falls_back_without_marking_down(self):
        self.ready()

        def post(url, **kwargs):
            return raw_reply(404, b'{"error": "model not found"}') if url == CHAT_URL else groq_reply()

        plan = self.plan()
        with patch("app.providers.httpx.post", side_effect=post):
            self.assertEqual(plan.ask("summarize", SYSTEM, PROMPT, 100, "low", 5)[1], "ok")
        self.assertEqual(plan.last_provider, "groq")
        self.assertTrue(local_models.health(plan.settings)["reachable"])


class HealthTest(LocalBase):
    def test_ready_report_has_exactly_the_agreed_keys(self):
        get = self.ready("fake-model:latest")
        report = local_models.health(settings())
        self.assertEqual(set(report), HEALTH_KEYS)
        self.assertEqual((report["enabled"], report["reachable"], report["model"], report["model_present"],
                          report["fast_model_present"], report["tasks"], report["error"]),
                         (True, True, "fake-model", True, None, ["summarize", "rewrite", "answer_low"], None))
        self.assertRegex(report["checked_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
        self.assertEqual(get.call_args.args[0], LOCAL_URL + "/api/tags")
        timeout = get.call_args.kwargs["timeout"]
        self.assertEqual((timeout.read, timeout.connect), (2.0, 1.0))

    def test_a_model_counts_as_present_by_name_or_name_with_latest(self):
        self.ready("fake-model", "other:7b")
        self.assertTrue(local_models.health(settings())["model_present"])
        local_models._cache.clear()
        with patch("app.local_models.httpx.get", return_value=tags("qwen2.5-coder:3b")):
            self.assertTrue(local_models.health(settings(ollama_model="qwen2.5-coder:3b"))["model_present"])
            self.assertFalse(local_models.health(settings(ollama_model="qwen2.5-coder"))["model_present"])

    def test_a_model_that_is_not_pulled_is_reported_and_skipped(self):
        self.ready("something-else:7b")
        report = local_models.health(settings())
        self.assertEqual((report["enabled"], report["reachable"], report["model_present"]), (True, True, False))
        self.assertFalse(local_models.is_ready(settings()))
        self.assertEqual(routes_for("summarize", settings()), ROUTES["summarize"])
        self.assertEqual([r.provider.name for r in self.plan().routes("summarize")], ["groq"])

    def test_a_stopped_server_is_reported_with_the_error_class_and_no_url(self):
        with patch("app.local_models.httpx.get", side_effect=httpx.ConnectError("refused to http://127.0.0.1:11434")):
            report = local_models.health(settings())
        self.assertEqual((report["enabled"], report["reachable"], report["model_present"], report["error"]),
                         (True, False, None, "ConnectError"))
        self.assertNotIn("127.0.0.1", json.dumps(report))

    def test_http_errors_and_garbage_from_the_server(self):
        cases = [(tags(status=500), "HTTP 500"), (tags(status=404), "HTTP 404"),
                 (raw_reply(200, b"<html>not ollama</html>", LOCAL_URL + "/api/tags"), "JSONDecodeError"),
                 (raw_reply(200, b'{"models": "none"}', LOCAL_URL + "/api/tags"), "BadResponse"),
                 (raw_reply(200, b"[]", LOCAL_URL + "/api/tags"), "BadResponse")]
        for response, error in cases:
            local_models._cache.clear()
            with patch("app.local_models.httpx.get", return_value=response):
                report = local_models.health(settings())
            self.assertEqual((report["reachable"], report["error"]), (False, error), error)
        local_models._cache.clear()  # entries without a name are ignored
        with patch("app.local_models.httpx.get", return_value=raw_reply(200, b'{"models": [{}, 3, {"name": "fake-model"}]}',
                                                                         LOCAL_URL + "/api/tags")):
            self.assertTrue(local_models.health(settings())["model_present"])

    def test_the_report_is_cached_and_force_checks_again(self):
        get = self.ready()
        for _ in range(3):
            local_models.health(settings())
        self.assertEqual(get.call_count, 1)
        local_models.health(settings(), force=True)
        self.assertEqual(get.call_count, 2)
        local_models.health(settings(ollama_model="another"))  # another model is another cache entry
        self.assertEqual(get.call_count, 3)

    def test_the_cache_does_not_hand_out_its_own_dict(self):
        self.ready()
        local_models.health(settings())["tasks"].append("junk")
        self.assertEqual(local_models.health(settings())["tasks"], ["summarize", "rewrite", "answer_low"])

    def test_health_module_function_is_the_same_report(self):
        self.ready()
        self.assertEqual(health.local_model_status(settings()), local_models.health(settings()))


class UrlGuardTest(LocalBase):
    def test_a_url_on_another_machine_is_refused_without_any_network_call(self):
        away = settings(ollama_url="http://10.0.0.5:11434")
        with patch("app.local_models.httpx.get") as get, patch("app.providers.httpx.post") as post:
            report = local_models.health(away)
            self.assertFalse(local_models.is_ready(away))
            self.assertEqual(routes_for("summarize", away), ROUTES["summarize"])
            self.assertEqual([r.provider.name for r in Plan(NoCredentials(), away, Person()).routes("summarize")], ["groq"])
        get.assert_not_called()
        post.assert_not_called()
        self.assertEqual((report["enabled"], report["reachable"]), (False, None))
        self.assertEqual(report["error"], "DEVHIVE_OLLAMA_URL is not on this machine; set DEVHIVE_OLLAMA_ALLOW_REMOTE=true to allow it")
        self.assertEqual(set(report), HEALTH_KEYS)
        self.assertNotIn("10.0.0.5", json.dumps(report))

    def test_the_explicit_flag_allows_it(self):
        with patch("app.local_models.httpx.get", return_value=tags("fake-model")) as get:
            report = local_models.health(settings(ollama_url="http://10.0.0.5:11434", ollama_allow_remote=True))
        self.assertEqual((report["enabled"], report["reachable"], report["error"]), (True, True, None))
        self.assertEqual(get.call_args.args[0], "http://10.0.0.5:11434/api/tags")
        self.assertNotIn("10.0.0.5", json.dumps(report))

    def test_loopback_names_pass_and_look_alikes_do_not(self):
        for url in ("http://127.0.0.1:11434", "http://localhost:11434", "http://LOCALHOST:11434", "http://[::1]:11434"):
            self.assertTrue(local_models.url_allowed(settings(ollama_url=url)), url)
        for url in ("http://127.0.0.1.evil.example:11434", "http://localhost.evil.example", "http://localhost@evil.example:11434",
                    "http://evil.example/127.0.0.1", "http://192.168.1.20:11434", "http://0.0.0.0:11434", ""):
            self.assertFalse(local_models.url_allowed(settings(ollama_url=url)), url)

    def test_the_guard_comes_before_the_model_check(self):
        away = settings(ollama_url="http://10.0.0.5:11434", ollama_model="", local_tasks=())
        self.assertIsNone(local_models.health(away)["error"])  # nothing is switched on, so nothing to refuse


class WarmUpTest(LocalBase):
    def test_warm_up_sends_one_token_call_with_keep_alive(self):
        self.ready()
        with patch("app.providers.httpx.post", return_value=local_reply("Hi")) as post:
            local_models.warm(settings())
        self.assertEqual(post.call_count, 1)
        body = post.call_args.kwargs["json"]
        self.assertEqual((body["options"]["num_predict"], body["keep_alive"]), (1, "10m"))
        self.assertNotIn("Authorization", post.call_args.kwargs["headers"])

    def test_warm_up_does_nothing_when_off_unready_or_remote(self):
        with patch("app.providers.httpx.post") as post, patch("app.local_models.httpx.get") as get:
            local_models.warm(settings(ollama_model=""))
            local_models.warm(settings(ollama_url="http://10.0.0.5:11434"))
        post.assert_not_called()
        get.assert_not_called()
        with patch("app.providers.httpx.post") as post, patch("app.local_models.httpx.get", side_effect=httpx.ConnectError("x")):
            local_models.warm(settings())
        post.assert_not_called()

    def test_a_failed_warm_up_is_logged_and_never_raised(self):
        self.ready()
        with patch("app.providers.httpx.post", side_effect=httpx.ReadTimeout("slow")):
            with self.assertLogs("devhive.local", level="WARNING"):
                local_models.warm(settings())
        local_models._cache.clear()
        self.ready()
        with patch("app.providers.call", side_effect=RuntimeError("boom")):
            with self.assertLogs("devhive.local", level="WARNING"):
                local_models.warm(settings())

    def test_health_warm_covers_the_local_model_without_an_embedding_model(self):
        with patch("app.health.local_models.warm") as warm:
            health.warm(settings())  # no embedding model: the old early return must not skip the local warm-up
        warm.assert_called_once()


class UsageTest(LocalBase):
    def test_local_tokens_do_not_count_toward_the_daily_cap(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        config = Settings("sqlite://", SECRET, workspace_daily_tokens=100)
        with Session(engine) as db:
            usage.record(db, "p1", {"ollama": {"tokens": 1000, "calls": 4}})
            db.commit()
            self.assertFalse(usage.over_cap(db, config, "p1"))
            self.assertEqual(usage.used_today(db, "p1"), {"ollama": {"tokens": 1000, "calls": 4}})  # still shown
            usage.record(db, "p1", {"groq": {"tokens": 99, "calls": 1}})
            db.commit()
            self.assertFalse(usage.over_cap(db, config, "p1"))
            usage.record(db, "p1", {"groq": {"tokens": 1, "calls": 1}})
            db.commit()
            self.assertTrue(usage.over_cap(db, config, "p1"))
            self.assertFalse(usage.over_cap(db, config, "someone-else"))
        self.assertEqual(usage.FREE_PROVIDERS, frozenset({"ollama"}))
        engine.dispose()


class HealthEndpointTest(LocalBase):
    def app_for(self, config: Settings):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        url = f"sqlite:///{Path(folder.name, 'health.db').as_posix()}"
        app = create_app(Settings(url, SECRET, **{k: getattr(config, k) for k in (
            "ollama_model", "local_tasks", "groq_api_key")}))
        self.addCleanup(app.state.engine.dispose)
        return app

    def test_health_shows_the_local_model_block_without_any_url(self):
        get = self.ready()
        body = TestClient(self.app_for(settings())).get("/health").json()
        self.assertEqual(set(body["local_model"]), HEALTH_KEYS)
        self.assertEqual((body["local_model"]["enabled"], body["local_model"]["reachable"],
                          body["local_model"]["model_present"]), (True, True, True))
        self.assertEqual(body["database"], "ok")
        self.assertNotIn("http", json.dumps(body))
        self.assertNotIn("127.0.0.1", json.dumps(body))
        self.assertGreaterEqual(get.call_count, 1)

    def test_health_with_nothing_configured_makes_no_call(self):
        with patch("app.local_models.httpx.get") as get:
            body = TestClient(self.app_for(Settings("sqlite://", SECRET))).get("/health").json()
        get.assert_not_called()
        self.assertFalse(body["local_model"]["enabled"])


if __name__ == "__main__":
    unittest.main()
