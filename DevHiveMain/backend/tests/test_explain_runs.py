"""Durable explain runs: the engine (planning, packing, parsing, folding), the worker (leases, resuming, patience)
and what they leave in the database. No test makes a real model call and none really sleeps: a fake clock stands in
for time, the model is a scripted stand-in for `httpx.post`, and the worker is driven by `run_pending`."""

import json
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import httpx

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from app import explain_runs as engine, explain_worker as worker, providers, retention
from app.config import Settings
from app.main import create_app
from app.models import (AnswerCache, ExplainPart, ExplainRun, ExplainRunFile, FileExplanation, LLMUsage, QuestionLog,
                        WorkspaceSettings)
from app.permissions import repository_for
from helpers import give_github_token
from test_flow import FakeGitHub, SHA

SECRET = "testing-secret-at-least-32-characters-long"
GROQ_KEY = "gsk_shared_workspace_key_1234567890abcdef"
HEAD_A, HEAD_B = "c" * 40, "d" * 40


def module(name: str, functions: int = 6, imports: tuple[str, ...] = ()) -> str:
    """A small Python file: `functions` two-line functions, each its own chunk-sized definition."""
    head = "".join(f"from {target} import value as {target.replace('.', '_')}_value\n" for target in imports)
    body = "".join(f"def {name}_step{n}(value):\n    return value + {n}  # {name} step {n}\n\n" for n in range(functions))
    return f'"""{name}: a test module."""\n{head}\n{body}'


DEFAULT_FILES = {
    "core/engine.py": module("engine", 6, ("core.store",)) + "def calibrate_flux_capacitor(level):\n    return level * 88\n",
    "core/store.py": module("store", 6),
    "core/cache.py": module("cache", 5, ("core.store",)),
    "api/routes.py": module("routes", 6, ("core.engine",)),
    "api/auth.py": module("auth", 5),
    "web/ui.py": module("ui", 4, ("api.routes",)),
    "docs/README.md": "# Docs\nThe guide explains deployment of the service.\n",
    "core/leaky.py": 'KEY = "AKIAABCDEFGHIJKLMNOP"\n',
}


class ExplainGitHub(FakeGitHub):
    """A repository whose files and head commit the test sets (class attributes), so a second sync changes the index."""
    FILES: dict = {}
    HEAD = HEAD_A

    def commits(self, owner, name, branch, limit):
        return [{"sha": self.HEAD}]

    def commit(self, owner, name, sha):
        return {"sha": sha, "parents": [], "author": {"login": "alice-dev"},
                "commit": {"author": {"name": "Alice", "date": "2026-02-01T00:00:00Z"}, "message": "Build things",
                           "tree": {"sha": SHA}},
                "files": [{"filename": "core/engine.py", "status": "modified", "additions": 3, "deletions": 1, "patch": "@@ x"}]}

    def tree(self, owner, name, sha):
        return {"truncated": False, "tree": [{"path": path, "type": "blob", "size": len(text)} for path, text in self.FILES.items()]}

    def archive(self, owner, name, sha):
        return dict(self.FILES)

    def file(self, owner, name, branch, path):
        return {"path": path, "branch": branch, "content": self.FILES.get(path, ""), "sha": SHA, "github_url": "https://github.com"}


class FakeClock:
    """Time that moves only when something sleeps. Stands in for the `time` module inside providers.py."""

    def __init__(self):
        self.start = datetime.now(timezone.utc).replace(microsecond=0)
        self.seconds = 0.0
        self.sleeps: list[float] = []
        self.on_sleep = []

    def monotonic(self) -> float:
        return self.seconds

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.seconds += seconds
        for hook in list(self.on_sleep):
            hook(self)

    def now(self) -> datetime:
        return self.start + timedelta(seconds=self.seconds)

    def gmtime(self, *args):
        import time as real
        return real.gmtime((self.start + timedelta(seconds=self.seconds)).timestamp())

    def strftime(self, *args):
        import time as real
        return real.strftime(*args)

    def advance(self, seconds: float) -> None:
        self.seconds += seconds


class FakeModel:
    """A stand-in for `httpx.post` that answers each kind of step sensibly and can be told to misbehave.

    `script` holds one-shot behaviours, used in order by the next calls to a file or folding step (never the
    search-hint call): ("429",), ("500",), ("empty",), ("text", "...") or ("make", function(system, user) -> text)."""

    def __init__(self, tokens: int = 500):
        self.calls: list[dict] = []
        self.script: list[tuple] = []
        self.tokens = tokens
        self.bad_label = ""
        self.skip: set[str] = set()  # paths the model never writes about
        self.fail: dict[str, int] = {}  # kind of step -> how many of its calls get a 500 (-1: all of them)
        self.on_call = None  # called with (model, call) just before a reply is made

    @staticmethod
    def kind(system: str) -> str:
        if "Write one section per file" in system:
            return "files"
        if "3 to 6 sentences" in system:
            return "folder"
        if "Where to start reading" in system or "Answer the question in Markdown" in system:
            return "final"
        return "hint"

    def default(self, kind: str, user: str) -> str:
        if kind == "hint":
            return "engine store routes"
        if kind == "files":
            blocks = re.findall(r"=== \[(S\d+)\] (\S+) \(lines (\d+)-(\d+) of (\d+)", user)
            return "\n\n".join(f"## {path}\n**Provides** Handles {path}.\n**Key parts**\n- step: does work ({path}:L1-L1)\n"
                               f"**Connections** none shown" for _, path, *_ in blocks if path not in self.skip)
        labels = list(dict.fromkeys(re.findall(r"\[(S\d+)\]", user)))
        cited = " ".join(f"[{label}]" for label in labels)
        if kind == "folder":
            return f"These files work together {cited}."
        return f"Here is the answer {cited} {self.bad_label}".strip()

    def post(self, url, **kwargs):
        payload = kwargs["json"]
        system, user = payload["messages"][0]["content"], payload["messages"][1]["content"]
        kind = self.kind(system)
        call = {"kind": kind, "system": system, "user": user, "payload": payload, "url": url}
        self.calls.append(call)
        if self.on_call is not None:
            self.on_call(self, call)
        step = self.script.pop(0) if self.script and kind != "hint" else None
        request = httpx.Request("POST", url)
        if self.fail.get(kind):
            self.fail[kind] -= 1 if self.fail[kind] > 0 else 0
            return httpx.Response(500, request=request)
        if step is not None and step[0] in ("429", "500"):
            return httpx.Response(int(step[0]), request=request)
        if step is not None and step[0] == "empty":
            return httpx.Response(200, request=request, json={"choices": [{"finish_reason": "length", "message": {"content": ""}}],
                                                              "usage": {"total_tokens": self.tokens}})
        if step is not None and step[0] == "text":
            text = step[1]
        elif step is not None and step[0] == "make":
            text = step[1](system, user)
        else:
            text = self.default(kind, user)
        if url.endswith("/api/chat"):  # the local model speaks its own format
            return httpx.Response(200, request=request, json={"message": {"role": "assistant", "content": text}, "done": True,
                                                              "done_reason": "stop", "prompt_eval_count": 50, "eval_count": 20})
        return httpx.Response(200, request=request, json={"choices": [{"message": {"content": text}}],
                                                          "usage": {"total_tokens": self.tokens}})

    def of(self, kind: str) -> list[dict]:
        return [call for call in self.calls if call["kind"] == kind]

    def files_in(self, call: dict) -> list[str]:
        return re.findall(r"=== \[S\d+\] (\S+) \(lines", call["user"])


class ExplainBase(unittest.TestCase):
    """An owner, a workspace and a synced repository, a fake clock, a scripted model and no worker thread."""
    files = DEFAULT_FILES
    settings_extra: dict = {}

    def setUp(self):
        for bucket in providers.BUCKETS.values():
            bucket.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        ExplainGitHub.FILES, ExplainGitHub.HEAD = dict(self.files), HEAD_A
        self.clock, self.model = FakeClock(), FakeModel()
        self.patches = [patch("app.routes.auth.GitHubClient", ExplainGitHub),
                        patch("app.routes.repositories.GitHubClient", ExplainGitHub),
                        patch("app.providers.httpx.post", side_effect=self.model.post),
                        patch("app.providers.time", self.clock),
                        patch("app.explain_runs.utcnow", self.clock.now),
                        patch("app.explain_worker._sleep", self.clock.sleep),
                        patch("app.explain_worker.jitter", lambda seconds: seconds)]
        for item in self.patches:
            item.start()
        self.settings = Settings(self.db_url, SECRET, groq_api_key=GROQ_KEY, groq_tpm=7000, **self.settings_extra)
        self.app = create_app(self.settings)
        self.client = TestClient(self.app)
        self.factory = self.app.state.session_factory
        self.owner, self.owner_headers = self.register("owner@example.com", "Owner")
        project = self.client.post("/projects", headers=self.owner_headers, json={"name": "Demo"}).json()
        self.project_id = project["id"]
        give_github_token(self.app, self.owner["id"], "owner-github-token-with-many-characters")
        self.repo_id = self.client.post(f"/projects/{self.project_id}/repositories", headers=self.owner_headers,
                                        json={"github_owner": "team", "github_name": "alpha"}).json()["id"]
        self.sync()

    def tearDown(self):
        self.client.close()
        for item in self.patches:
            item.stop()
        self.app.state.engine.dispose()
        self.tmp.cleanup()

    # --- the app ---

    def register(self, email, name):
        response = self.client.post("/auth/register", json={"email": email, "name": name, "password": "very-long-test-password"})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["user"], {"Authorization": "Bearer " + response.json()["token"]}

    def sync(self):
        reply = self.client.post(f"/repositories/{self.repo_id}/sync", headers=self.owner_headers,
                                 params={"branch": "main", "limit": 50})
        self.assertEqual(reply.status_code, 200, reply.text)

    def context(self, db, user_id=None):
        from app.models import User
        user = db.get(User, user_id or self.owner["id"])
        repo, project = repository_for(db, self.repo_id, user)
        return user, repo, project

    # --- runs ---

    def create(self, mode="walkthrough", scope=(), question="", max_files=None, fresh=False, context=(), user_id=None):
        with self.factory() as db:
            user, repo, project = self.context(db, user_id)
            run, outcome = engine.create_run(db, self.settings, user, repo, project, branch="main", scope=list(scope), mode=mode,
                                             question=question, max_files=max_files, context=list(context), fresh=fresh)
            return run.id, outcome

    def estimate(self, mode="walkthrough", scope=(), question="", max_files=None):
        with self.factory() as db:
            user, repo, project = self.context(db)
            return engine.estimate_run(db, self.settings, user, repo, project, branch="main", scope=list(scope), mode=mode,
                                       question=question, max_files=max_files)

    def work(self, **kwargs):
        return worker.run_pending(self.factory, self.settings, **kwargs)

    def row(self, run_id) -> ExplainRun:
        with self.factory() as db:
            row = db.get(ExplainRun, run_id)
            db.expunge(row)
            return row

    def files_of(self, run_id) -> dict[str, ExplainRunFile]:
        with self.factory() as db:
            rows = db.execute(select(ExplainRunFile).where(ExplainRunFile.run_id == run_id)).scalars().all()
            return {row.path: row for row in rows}

    def parts_of(self, run_id) -> list[ExplainPart]:
        with self.factory() as db:
            return db.execute(select(ExplainPart).where(ExplainPart.run_id == run_id).order_by(ExplainPart.seq)).scalars().all()

    def view(self, run_id, after_rev=None):
        with self.factory() as db:
            user, _, project = self.context(db)
            return engine.run_view(db, db.get(ExplainRun, run_id), user, project, after_rev)

    def scalar(self, statement):
        with self.factory() as db:
            return db.execute(statement).scalar_one()


def bulk(folders: int = 3, per_folder: int = 10, functions: int = 3) -> dict:
    """`folders` x `per_folder` small modules; each imports the one before it in its folder."""
    files = {}
    for f in range(folders):
        for n in range(per_folder):
            imports = (f"pkg{f}.mod{n - 1:02d}",) if n else ()
            files[f"pkg{f}/mod{n:02d}.py"] = module(f"pkg{f}_mod{n:02d}", functions, imports)
    return files


def waiting_text(base):
    """Collect the wait_reason text the run shows while the worker sleeps."""
    seen = []

    def hook(clock):
        with base.factory() as db:
            reason = db.execute(select(ExplainRun.wait_reason)).scalars().first()
        if reason and reason not in seen:
            seen.append(reason)
    return seen, hook


class FocusTest(ExplainBase):
    def test_a_pointed_question_stays_pointed_at_every_depth(self):
        from app.retrieval import is_broad
        self.assertFalse(is_broad("where is drawBoxes", [], "very_high"))
        self.assertTrue(is_broad("what does each folder do", [], "very_high"))

    def test_a_question_run_reads_seeds_and_their_neighbours_within_the_cap(self):
        run_id, _ = self.create("question", question="How does calibrate_flux_capacitor work?", max_files=4)
        files = self.files_of(run_id)
        self.assertLessEqual(len(files), 4)
        self.assertEqual(files["core/engine.py"].role, "seed")
        self.assertIn("defines a name in the question", files["core/engine.py"].reason)
        neighbours = {path: f for path, f in files.items() if f.role == "neighbour"}
        self.assertTrue(neighbours)
        self.assertEqual(files["core/store.py"].reason, "imported by core/engine.py")
        self.assertIn(files["api/routes.py"].reason, {"imports core/engine.py", "matches the question"})  # it may match as well
        self.assertTrue(all(f.role in ("seed", "neighbour") and f.reason for f in files.values()))
        self.assertNotIn("docs/README.md", files)  # nothing links it and it does not match
        selection = json.loads(self.row(run_id).selection_json)
        self.assertEqual(selection["cap"], 4)
        self.assertEqual(selection["seeds"] + selection["neighbours"], len(files))

    def test_a_run_reads_a_wider_set_when_the_cap_allows_and_broad_questions_visit_every_folder(self):
        run_id, _ = self.create("question", question="What does each folder do?", max_files=6)
        folders = {f.group_key for f in self.files_of(run_id).values()}
        self.assertTrue({"core", "api", "web"} <= folders, folders)


class StepsAreSavedTest(ExplainBase):
    def test_each_step_is_saved_as_it_finishes_and_the_overview_rides_in_every_prompt(self):
        run_id, _ = self.create()
        total = self.row(run_id).parts_total
        self.assertEqual(total, 2)
        seen_done = []
        for _ in range(total + 3):
            self.work(max_steps=1)
            done = [p for p in self.parts_of(run_id) if p.status == "done"]
            seen_done.append(len(done))
            for part in done:
                self.assertGreater(part.tokens, 0)
            if self.row(run_id).status == "done":
                break
        self.assertEqual(seen_done[:3], [1, 2, 3])  # one more finished part after each step: two file steps, then the answer
        run = self.row(run_id)
        self.assertEqual((run.status, run.answer_status), ("done", "ok"))
        self.assertIn("index covers 8/8", run.answer)  # the coverage line says how much of the branch the index holds
        overview = run.overview_text
        self.assertTrue(overview)
        for call in self.model.calls:
            if call["kind"] != "hint":
                self.assertIn(overview, call["user"], call["kind"])

    def test_every_finished_step_leaves_its_notes_in_the_database_before_the_next_begins(self):
        run_id, _ = self.create()
        snapshots = []

        def peek(model, call):
            if call["kind"] == "files":
                snapshots.append(sorted(path for path, f in self.files_of(run_id).items() if f.status == "done"))
        self.model.on_call = peek
        self.work()
        self.assertEqual(snapshots[0], [])
        self.assertGreater(len(snapshots[1]), 0)  # the first step's files were saved before the second call went out

    def test_tokens_and_calls_are_added_up_in_the_run_and_the_usage_meter(self):
        run_id, _ = self.create()
        self.work()
        run = self.row(run_id)
        parts = self.parts_of(run_id)
        self.assertEqual(run.tokens, sum(p.tokens for p in parts))
        self.assertEqual(run.calls, len(self.model.calls))
        used = self.scalar(select(func.sum(LLMUsage.tokens)))
        self.assertEqual(used, run.tokens)
        self.assertEqual(run.provider, "groq")


class RestartTest(ExplainBase):
    def test_a_run_survives_the_death_of_its_worker_without_repeating_a_finished_step(self):
        run_id, _ = self.create()
        self.assertEqual(self.work(max_steps=1, owner="owner-a", release=False), 1)  # A finishes a step and dies
        run = self.row(run_id)
        self.assertEqual(run.lease_owner, "owner-a")
        self.assertEqual(self.work(owner="owner-b"), 0)  # A's lease is still good: B finds nothing to claim
        self.clock.advance(61)
        self.assertGreaterEqual(self.work(owner="owner-b"), 1)
        run = self.row(run_id)
        self.assertEqual((run.status, run.resumes, run.lease_owner), ("done", 1, None))
        file_calls = self.model.of("files")
        self.assertEqual(len(file_calls), len([p for p in self.parts_of(run_id) if p.kind == "files"]))
        seen = [tuple(self.model.files_in(call)) for call in file_calls]
        self.assertEqual(len(seen), len(set(seen)))  # no step was asked twice

    def test_a_step_left_running_by_a_dead_worker_goes_back_to_pending_and_is_done_once(self):
        run_id, _ = self.create()
        self.work(max_steps=1, owner="owner-a", release=False)
        with self.factory() as db:  # A had begun the second step when it died
            db.execute(update(ExplainPart).where(ExplainPart.run_id == run_id, ExplainPart.seq == 2).values(status="running", attempts=1))
            db.commit()
        self.clock.advance(61)
        taker = worker.Worker(self.factory, self.settings, owner="owner-b", max_steps=0, release=False)
        claimed = taker.claim()
        taker.work(*claimed)  # picks the run up and stops before any step
        self.assertEqual(self.parts_of(run_id)[1].status, "pending")  # the step the dead worker had begun is back in line
        self.assertEqual(self.row(run_id).resumes, 1)
        taker.max_steps = None
        taker.work(claimed[0], False)
        second = self.parts_of(run_id)[1]
        self.assertEqual((second.status, second.attempts), ("done", 2))  # the dead attempt counts
        self.assertEqual(len(self.model.of("files")), 2)

    def test_too_many_restarts_fail_the_run_as_interrupted(self):
        run_id, _ = self.create()
        for index in range(worker.MAX_RESUMES + 3):
            dying = worker.Worker(self.factory, self.settings, owner=f"dead-{index}", max_steps=0, release=False)
            claimed = dying.claim()
            if claimed is None:
                break
            dying.work(*claimed)  # picked up, and the process dies before a step is done
            self.clock.advance(61)
        run = self.row(run_id)
        self.assertEqual((run.status, run.status_reason), ("failed", "interrupted"))
        self.assertEqual(run.resumes, worker.MAX_RESUMES + 1)
        self.assertEqual(self.model.calls, [])

    def test_a_clean_stop_lets_go_of_the_lease_so_the_next_worker_does_not_count_a_resume(self):
        run_id, _ = self.create()
        self.work(max_steps=1)
        self.assertIsNone(self.row(run_id).lease_owner)
        self.work()
        self.assertEqual(self.row(run_id).resumes, 0)


class LeaseTest(ExplainBase):
    def test_only_one_of_many_claimants_wins_a_run(self):
        import threading
        run_id, _ = self.create()
        results, barrier = [], threading.Barrier(8)

        def claim(index):
            mine = worker.Worker(self.factory, self.settings, owner=f"claimant-{index}")
            barrier.wait()
            results.append((index, mine.claim()))

        threads = [threading.Thread(target=claim, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        winners = [index for index, claimed in results if claimed is not None]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(self.row(run_id).lease_owner, f"claimant-{winners[0]}")

    def test_a_worker_that_lost_its_lease_writes_nothing(self):
        run_id, _ = self.create()
        mine = worker.Worker(self.factory, self.settings, owner="me")
        self.assertIsNotNone(mine.claim())
        before = self.row(run_id).rev
        with self.factory() as db:  # somebody else holds it now
            db.execute(update(ExplainRun).where(ExplainRun.id == run_id).values(lease_owner="thief"))
            db.commit()
        with self.assertRaises(worker.LeaseLost):
            mine.write(run_id, lambda db, run, rev: setattr(run, "error", "must not be written"))
        self.assertFalse(mine.heartbeat(run_id))
        run = self.row(run_id)
        self.assertEqual((run.error, run.rev, run.lease_owner), (None, before, "thief"))

    def test_a_step_finished_after_the_lease_was_lost_is_not_saved(self):
        run_id, _ = self.create()

        def steal(model, call):
            with self.factory() as db:
                db.execute(update(ExplainRun).where(ExplainRun.id == run_id).values(lease_owner="thief"))
                db.commit()
        self.model.on_call = steal
        self.work()
        run = self.row(run_id)
        self.assertEqual(run.lease_owner, "thief")
        self.assertEqual([p.status for p in self.parts_of(run_id)], ["running", "pending"])  # the paid-for step was dropped
        self.assertTrue(all(f.status == "pending" for f in self.files_of(run_id).values() if f.status != "skipped"))
        self.assertEqual((run.tokens, self.scalar(select(func.count()).select_from(LLMUsage))), (0, 0))
        self.assertEqual(self.scalar(select(func.count()).select_from(FileExplanation)), 0)

    def test_a_deleted_run_stops_the_worker_without_errors(self):
        run_id, _ = self.create()

        def remove(model, call):
            with self.factory() as db:
                engine.delete_run(db, db.get(ExplainRun, run_id))
                db.commit()
        self.model.on_call = remove
        self.work()
        self.assertEqual(self.scalar(select(func.count()).select_from(ExplainRun)), 0)
        self.assertEqual(len(self.model.of("files")), 1)


class RecoveryTest(ExplainBase):
    def test_a_rate_limited_step_is_tried_again_and_says_why_it_waits(self):
        run_id, _ = self.create()
        seen, hook = waiting_text(self)
        self.clock.on_sleep.append(hook)
        self.model.script = [("429",)]
        self.work()
        run = self.row(run_id)
        self.assertEqual((run.status, run.answer_status), ("done", "ok"))
        self.assertTrue(any("Groq's per-minute limit" in text and "retry in 20 s" in text and "attempt 2 of 4" in text
                            for text in seen), seen)
        self.assertEqual(self.parts_of(run_id)[0].attempts, 2)
        self.assertIsNone(run.wait_reason)
        self.assertGreaterEqual(sum(self.clock.sleeps), 20)

    def test_an_empty_reply_is_tried_again_with_more_room_and_its_tokens_are_counted(self):
        run_id, _ = self.create()
        self.model.script = [("empty",)]
        self.work()
        first, second = self.model.of("files")[:2]
        self.assertEqual(first["payload"]["max_completion_tokens"] + providers.REASONING_HEADROOM["groq"]["low"],
                         second["payload"]["max_completion_tokens"])  # headroom doubled: 500 more
        self.assertEqual(second["payload"]["reasoning_effort"], "low")
        run = self.row(run_id)
        self.assertEqual(run.status, "done")
        self.assertEqual(run.tokens, 500 * len(self.model.calls))  # the empty reply's tokens were spent and are counted
        self.assertEqual(self.scalar(select(func.sum(LLMUsage.tokens))), run.tokens)

    def test_a_step_that_fails_four_times_is_given_up_the_run_goes_on_and_nothing_is_cached(self):
        run_id, _ = self.create()
        seen, hook = waiting_text(self)
        self.clock.on_sleep.append(hook)
        self.model.script = [("429",)] * 4
        self.work()
        run = self.row(run_id)
        first = self.parts_of(run_id)[0]
        self.assertEqual((first.status, first.attempts, first.error), ("failed", 4, "rate_limited"))
        for seconds, attempt in ((20, 2), (60, 3), (120, 4)):  # the waits grow, and each says which try comes next
            self.assertTrue(any(f"retry in {seconds} s, attempt {attempt} of 4" in text for text in seen), (seconds, seen))
        self.assertGreaterEqual(sum(self.clock.sleeps), 20 + 60 + 120)  # and the provider's own per-minute window added more
        failed = [path for path, f in self.files_of(run_id).items() if f.status == "failed"]
        self.assertTrue(failed)
        self.assertEqual((run.status, run.answer_status), ("partial", "partial"))
        self.assertIn("**Not covered**", run.answer)
        for path in failed:
            self.assertIn(f"`{path}`", run.answer)
        self.assertEqual(self.scalar(select(func.count()).select_from(AnswerCache)), 0)
        explained = {row.path for row in self.explanations()}
        self.assertFalse(explained & set(failed))
        self.assertTrue(explained)  # the other step's files were saved

    def explanations(self):
        with self.factory() as db:
            return db.execute(select(FileExplanation)).scalars().all()

    def test_a_server_error_is_retried_like_a_rate_limit(self):
        run_id, _ = self.create()
        self.model.script = [("500",)]
        self.work()
        self.assertEqual(self.row(run_id).status, "done")
        self.assertEqual(self.parts_of(run_id)[0].attempts, 2)

    def test_a_reply_that_skips_a_file_gets_one_follow_up_for_that_file_only(self):
        run_id, _ = self.create()
        self.model.skip = {"core/cache.py"}
        calls_before = len(self.model.calls)
        self.work()
        files = self.files_of(run_id)
        self.assertEqual(files["core/cache.py"].status, "failed")  # still skipped on the follow-up
        self.assertEqual(files["core/engine.py"].status, "done")  # its siblings are kept
        follow = [call for call in self.model.of("files") if self.model.files_in(call) == ["core/cache.py"]]
        self.assertEqual(len(follow), 1)
        self.assertEqual(self.row(run_id).status, "partial")
        self.assertGreater(len(self.model.calls), calls_before)

    def test_a_reply_with_no_section_at_all_counts_as_empty(self):
        run_id, _ = self.create()
        self.model.script = [("text", "I cannot help with that.")]
        self.work()
        part = self.parts_of(run_id)[0]
        self.assertEqual((part.status, part.attempts), ("done", 2))
        self.assertEqual(self.model.of("files")[1]["payload"]["max_completion_tokens"] - self.model.of("files")[0]["payload"]["max_completion_tokens"], 500)


class PatienceTest(ExplainBase):
    files = {**bulk(3, 8, 3), "docs/README.md": "# Docs\n"}
    settings_extra = {"groq_rpd": 100}

    def test_three_failed_steps_in_a_row_make_the_run_wait_five_minutes_and_then_go_on(self):
        run_id, _ = self.create()
        self.assertGreaterEqual(self.row(run_id).parts_total, 4)
        self.model.script = [("429",)] * 12
        self.work()
        run = self.row(run_id)
        self.assertEqual(run.status, "waiting")
        self.assertIsNone(run.lease_owner)
        self.assertIn("Several steps in a row failed", run.wait_reason)
        wait = (engine.utc(run.not_before) - self.clock.now()).total_seconds()
        self.assertTrue(299 <= wait <= 301, wait)
        self.assertEqual([p.status for p in self.parts_of(run_id)][:3], ["failed"] * 3)
        calls = len(self.model.calls)
        self.assertEqual(self.work(), 0)  # five minutes have not passed
        self.assertEqual(len(self.model.calls), calls)
        self.clock.advance(301)
        self.work()
        run = self.row(run_id)
        self.assertEqual(run.status, "partial")  # it resumed on its own and finished what it could
        self.assertGreater(len(self.model.calls), calls)
        self.assertEqual(run.files_failed, len([f for f in self.files_of(run_id).values() if f.status == "failed"]))

    def test_running_out_of_requests_for_the_day_waits_until_midnight(self):
        run_id, _ = self.create()
        bucket = providers.BUCKETS["groq"]
        with bucket.lock:
            bucket.day, bucket.day_calls = self.clock.strftime("%Y-%m-%d", self.clock.gmtime()), 99  # one request left today
        self.work()
        run = self.row(run_id)
        self.assertEqual((run.status, run.status_reason), ("waiting", "daily_quota"))
        self.assertEqual(len(self.model.calls), 1)
        self.assertIsNone(run.lease_owner)
        at = engine.utc(run.not_before)
        self.assertEqual((at.hour, at.minute), (0, 0))
        self.assertGreater(at, self.clock.now())
        self.assertEqual(self.work(), 0)  # nothing to do until then

    def test_the_estimate_refuses_a_run_that_needs_more_requests_than_are_left(self):
        bucket = providers.BUCKETS["groq"]
        with bucket.lock:
            bucket.day, bucket.day_calls = self.clock.strftime("%Y-%m-%d", self.clock.gmtime()), 99
        estimate = self.estimate()
        self.assertEqual(estimate["quota_left"], 1)
        self.assertEqual(estimate["blocked"]["reason"], "daily_quota")
        with self.assertRaises(engine.RunRefused) as raised:
            self.create()
        self.assertEqual((raised.exception.status, raised.exception.reason), (409, "daily_quota"))


class ReuseTest(ExplainBase):
    def calls_with_files(self):
        return [path for call in self.model.of("files") for path in self.model.files_in(call)]

    def test_a_second_walkthrough_of_unchanged_files_makes_no_file_calls(self):
        first, _ = self.create()
        self.work()
        asked = self.calls_with_files()
        self.assertTrue(asked)
        second, outcome = self.create(fresh=True)
        self.assertEqual(outcome, "created")
        self.assertEqual(self.row(second).parts_total, 0)
        self.work()
        self.assertEqual(self.calls_with_files(), asked)  # nothing new was read by a model
        files = self.files_of(second)
        self.assertTrue(all(f.status == "reused" and f.source == "cache" for p, f in files.items() if f.status != "skipped"))
        run = self.row(second)
        self.assertEqual((run.status, run.answer_status), ("done", "ok"))
        self.assertIn("reused", run.answer)
        self.assertRegex(files["core/store.py"].text, r"\[S\d+\]")  # the label is this run's own
        self.assertEqual(files["core/store.py"].text.count("[S"), 1)

    def test_a_changed_file_is_read_again_and_the_others_are_reused(self):
        self.create()
        self.work()
        ExplainGitHub.FILES = {**self.files, "core/store.py": module("store", 9)}
        ExplainGitHub.HEAD = HEAD_B
        self.sync()
        before = len(self.model.of("files"))
        second, _ = self.create(fresh=True)
        self.work()
        asked = [self.model.files_in(call) for call in self.model.of("files")[before:]]
        self.assertEqual(asked, [["core/store.py"]])
        files = self.files_of(second)
        self.assertEqual(files["core/store.py"].source, "model")
        self.assertEqual(files["core/engine.py"].status, "reused")

    def test_a_question_run_always_reads_its_seeds_and_never_saves_its_notes(self):
        self.create()
        self.work()
        saved = self.scalar(select(func.count()).select_from(FileExplanation))
        asked = len(self.model.of("files"))
        run_id, _ = self.create("question", question="How does calibrate_flux_capacitor work?", max_files=4)
        self.work()
        files = self.files_of(run_id)
        seeds = [path for path, f in files.items() if f.role == "seed"]
        read = [path for call in self.model.of("files")[asked:] for path in self.model.files_in(call)]
        self.assertTrue(seeds)
        self.assertTrue(set(seeds) <= set(read))  # a seed is read for this question even though a walkthrough explained it
        self.assertTrue(all(files[path].source == "model" for path in seeds))
        reused = [path for path, f in files.items() if f.status == "reused"]
        self.assertTrue(all(files[path].role == "neighbour" for path in reused))  # only a neighbour may stand in as a saved note
        self.assertEqual(self.scalar(select(func.count()).select_from(FileExplanation)), saved)  # the question wrote nothing back

    def test_the_prompt_version_invalidates_every_saved_note(self):
        self.create()
        self.work()
        asked = len(self.calls_with_files())
        with patch("app.explain_runs.PROMPT_VERSION", "x2"):
            self.create(fresh=True)
            self.work()
        self.assertEqual(len(self.calls_with_files()), 2 * asked)


class PackingTest(ExplainBase):
    """Steps are sized for the smallest route (Groq at 7,000 tokens a minute), whichever answers first."""
    big = "".join(f"def huge_step{n}(value):\n    return value + {n}  # huge step {n}\n\n" for n in range(500))
    files = {**bulk(3, 10, 14), "big/huge.py": big}
    settings_extra = {"gemini_api_key": "AIza" + "a1B2c3D4e5" * 3 + "xyz12", "gemini_tpm": 250000}

    def tokens_of(self, call):
        payload = call["payload"]
        completion = payload.get("max_completion_tokens") or payload.get("max_tokens")
        return (len(call["system"]) + len(call["user"])) / 3.2 + completion

    def test_every_step_fits_groq_even_when_gemini_answers_first(self):
        self.create()
        self.work()
        file_calls = self.model.of("files")
        self.assertGreater(len(file_calls), 4)
        self.assertTrue(any("generativelanguage" in call["url"] for call in file_calls))  # Gemini took them
        for call in file_calls:
            # What the packing counted for Groq: the text, the completion, 500 tokens of reasoning room and 200 of framing.
            headroom_used = providers.REASONING_HEADROOM["gemini"]["low"]
            groq_view = self.tokens_of(call) - headroom_used + providers.REASONING_HEADROOM["groq"]["low"] + 200
            self.assertLessEqual(groq_view, 7000 * 0.92, (self.model.files_in(call), groq_view))
            self.assertLessEqual(len(self.model.files_in(call)), 8)
        self.assertTrue(any(len(self.model.files_in(call)) > 1 for call in file_calls))  # steps hold several files

    def test_the_same_holds_on_groq_alone(self):
        self.settings = Settings(self.db_url, SECRET, groq_api_key=GROQ_KEY, groq_tpm=7000)
        self.create()
        self.work()
        for call in self.model.of("files"):
            self.assertLessEqual(self.tokens_of(call) + 200, 7000 * 0.92)

    def test_a_big_file_is_split_at_chunk_boundaries_that_start_a_definition(self):
        run_id, _ = self.create(scope=["big"])
        segments = [p for p in self.parts_of(run_id) if p.kind == "segment"]
        self.assertGreaterEqual(len(segments), 3)
        from app.models import FileChunk
        with self.factory() as db:
            chunks = db.execute(select(FileChunk).where(FileChunk.path == "big/huge.py").order_by(FileChunk.start_line)).scalars().all()
        items = [json.loads(p.items_json)[0] for p in segments]
        self.assertEqual(items[0]["start"], 1)
        self.assertEqual(items[-1]["end"], max(c.end_line for c in chunks))
        for item, nxt in zip(items, items[1:]):
            self.assertEqual(nxt["start"], item["end"] + 1)  # no line is left out or read twice
            self.assertIn(item["end"], {c.end_line for c in chunks})  # the cut falls where a chunk ends
            following = next(c for c in chunks if c.end_line > item["end"])
            self.assertTrue(following.symbol)  # and the next part opens on a chunk that starts a definition
        self.assertEqual([p.segment_index for p in segments], list(range(len(segments))))
        self.assertTrue(all(p.segment_count == len(segments) for p in segments))

    def test_segments_run_in_order_each_carrying_the_note_before_it(self):
        run_id, _ = self.create(scope=["big"])
        self.work()
        calls = [call for call in self.model.of("files")]
        self.assertTrue(all(self.model.files_in(call) == ["big/huge.py"] for call in calls))
        self.assertNotIn("Earlier notes on this file", calls[0]["user"])
        for call in calls[1:]:
            self.assertIn("Earlier notes on this file", call["user"])
        parts = [p for p in self.parts_of(run_id) if p.kind == "segment"]
        self.assertEqual([p.status for p in parts], ["done"] * len(parts))
        starts = [int(re.search(r"\(lines (\d+)-", call["user"]).group(1)) for call in calls]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(len(calls), len(parts))
        note = self.files_of(run_id)["big/huge.py"]
        self.assertEqual(note.status, "done")
        self.assertIn(note.label, note.text)

    def test_a_failed_part_of_a_big_file_fails_the_file_and_skips_its_later_parts(self):
        run_id, _ = self.create(scope=["big"])
        self.model.script = [("429",)] * 8  # the first part never succeeds: four tries, each on Gemini and then on Groq
        self.work()
        parts = [p for p in self.parts_of(run_id) if p.kind == "segment"]
        self.assertEqual([p.status for p in parts][:2], ["failed", "failed"])
        self.assertEqual(parts[1].error, "earlier_part")
        self.assertEqual(len(self.model.of("files")), 8)  # no call was made for the later parts
        self.assertEqual(self.files_of(run_id)["big/huge.py"].status, "failed")


class SynthesisTest(ExplainBase):
    files = bulk(6, 10, 3)

    def test_sixty_files_fold_by_folder_and_every_label_survives_while_a_bad_one_is_stripped(self):
        self.model.bad_label = "[S999]"
        run_id, _ = self.create()
        self.work()
        run = self.row(run_id)
        self.assertEqual((run.status, run.answer_status), ("done", "ok"), run.answer[-300:])
        parts = self.parts_of(run_id)
        folding = [p for p in parts if p.kind == "reduce" and p.group_key != "(final)"]
        self.assertEqual(len(folding), 6)  # one note per folder
        self.assertEqual({p.group_key for p in folding}, {f"pkg{n}" for n in range(6)})
        self.assertEqual(parts[-1].group_key, "(final)")
        for n in range(1, 61):
            self.assertIn(f"[S{n}]", run.answer)
        self.assertNotIn("S999", run.answer)
        result = json.loads(run.result_json)
        self.assertEqual(result["citation_check"]["removed"], 1)
        self.assertEqual(len(result["groups"]), 6)
        for call in self.model.of("folder"):
            self.assertIn("Notes:", call["user"])
        self.assertEqual(len(self.model.of("final")), 1)

    def test_a_failed_final_answer_leaves_the_folder_notes_as_a_partial_answer(self):
        self.model.fail = {"final": -1}
        run_id, _ = self.create()
        self.work()
        run = self.row(run_id)
        self.assertEqual((run.status, run.answer_status), ("partial", "partial"))
        for n in range(6):
            self.assertIn(f"### pkg{n}", run.answer)
        self.assertRegex(run.answer, r"\[S\d+\]")
        self.assertEqual(self.parts_of(run_id)[-1].status, "failed")
        self.assertEqual(self.scalar(select(func.count()).select_from(AnswerCache)), 0)

    def test_a_failed_folding_step_leaves_a_stand_in_note_so_nothing_is_lost(self):
        self.model.fail = {"folder": 4}  # the first folder's step fails every time it is tried
        run_id, _ = self.create()
        self.work()
        run = self.row(run_id)
        folding = [p for p in self.parts_of(run_id) if p.kind == "reduce" and p.group_key != "(final)"]
        failed = [p for p in folding if p.status == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertTrue(failed[0].text)  # a short stand-in made from its file notes
        self.assertRegex(failed[0].text, r"\[S\d+\]")
        self.assertEqual((run.status, run.answer_status), ("partial", "partial"))  # the answer was written from a degraded note
        self.assertEqual(len(self.model.of("final")), 1)

    def test_a_small_run_goes_straight_to_the_final_step(self):
        run_id, _ = self.create(scope=["pkg0"])
        self.work()
        kinds = [p.kind for p in self.parts_of(run_id)]
        self.assertEqual(kinds.count("reduce"), 1)

    def test_more_notes_than_one_step_holds_fold_in_levels(self):
        with patch("app.explain_runs.MAX_STEP_CHARS", 1800), patch("app.explain_runs.FOLDER_NOTE_CHARS", 700):
            run_id, _ = self.create()
            self.work()
        levels = {p.level for p in self.parts_of(run_id) if p.kind == "reduce"}
        run = self.row(run_id)
        self.assertEqual(run.status, "done", run.error)
        self.assertGreaterEqual(max(levels), 2)  # folder notes were folded again before the answer
        self.assertTrue(all(f"[S{n}]" in run.answer for n in range(1, 61)))


class PolicyTest(ExplainBase):
    def set_policy(self, answers):
        with self.factory() as db:
            db.merge(WorkspaceSettings(project_id=self.project_id, remote_answers=answers, remote_summaries=True))
            db.commit()

    def test_outside_ai_off_and_no_local_model_refuses_the_run_and_sends_nothing(self):
        self.set_policy(False)
        with self.assertRaises(engine.RunRefused) as raised:
            self.create()
        self.assertEqual((raised.exception.status, raised.exception.reason), (409, "workspace_off"))
        self.assertEqual(self.estimate()["blocked"]["reason"], "workspace_off")
        self.assertEqual(self.model.calls, [])

    def test_no_key_at_all_refuses_with_not_configured(self):
        bare = Settings(self.db_url, SECRET, groq_tpm=7000)
        with self.factory() as db:
            user, repo, project = self.context(db)
            with self.assertRaises(engine.RunRefused) as raised:
                engine.create_run(db, bare, user, repo, project, branch="main", scope=[], mode="walkthrough")
        self.assertEqual(raised.exception.reason, "not_configured")

    def test_a_local_model_alone_does_the_whole_run_when_outside_ai_is_off(self):
        self.set_policy(False)
        local = Settings(self.db_url, SECRET, groq_api_key=GROQ_KEY, groq_tpm=7000, ollama_model="fake-model",
                         local_tasks=("map", "reduce"))
        self.settings = local
        with patch("app.local_models.is_ready", return_value=True):
            run_id, outcome = self.create()
            self.work()
        self.assertEqual(outcome, "created")
        run = self.row(run_id)
        self.assertEqual((run.status, run.provider), ("done", "ollama"))
        self.assertTrue(self.model.calls)
        self.assertTrue(all(call["url"].endswith("/api/chat") for call in self.model.calls))  # only the local model was asked

    def test_switching_outside_ai_off_mid_run_pauses_the_run_before_the_next_call(self):
        run_id, _ = self.create()
        self.work(max_steps=1)
        calls = len(self.model.calls)
        self.set_policy(False)
        self.work()
        run = self.row(run_id)
        self.assertEqual((run.status, run.status_reason), ("paused", "workspace_off"))
        self.assertIn("switched off", run.wait_reason)
        self.assertIsNone(run.lease_owner)
        self.assertEqual(len(self.model.calls), calls)  # nothing more was sent
        self.set_policy(True)  # and it carries on when the policy allows again
        with self.factory() as db:
            engine.resume_run(db, self.settings, db.get(ExplainRun, run_id))
            db.commit()
        self.work()
        self.assertEqual(self.row(run_id).status, "done")

    def test_the_daily_budget_refuses_a_new_run_and_pauses_a_running_one_until_midnight(self):
        self.settings = Settings(self.db_url, SECRET, groq_api_key=GROQ_KEY, groq_tpm=7000, workspace_daily_tokens=20000)
        with self.factory() as db:
            from app import usage
            usage.record(db, self.project_id, {"groq": {"tokens": 20000, "calls": 1}})
            db.commit()
        with self.assertRaises(engine.RunRefused) as raised:
            self.create()
        self.assertEqual(raised.exception.reason, "budget_reached")
        with self.factory() as db:
            db.execute(update(LLMUsage).values(tokens=0))
            db.commit()
        self.model.tokens = 12000  # two steps spend the day's budget
        run_id, _ = self.create()
        self.work()
        run = self.row(run_id)
        self.assertEqual((run.status, run.status_reason), ("paused", "budget_reached"))
        self.assertGreater(engine.utc(run.not_before), self.clock.now())
        self.assertEqual(engine.utc(run.not_before).hour, 0)
        sent = len(self.model.calls)
        self.assertEqual(self.work(), 0)
        self.assertEqual(len(self.model.calls), sent)

    def test_secret_looking_files_are_never_sent(self):
        from app.models import FileChunk
        with self.factory() as db:  # an index from before secret names were left out
            db.add(FileChunk(repository_id=self.repo_id, branch="main", head_sha=HEAD_A, path="config/credentials.json", segment=0,
                             start_line=1, end_line=1, symbol=None, body='config/credentials.json\n{"token": "hunter2-hunter2"}',
                             embedding_json=json.dumps([0.0] * 384)))
            db.commit()
        run_id, _ = self.create()
        self.work()
        files = self.files_of(run_id)
        self.assertEqual((files["config/credentials.json"].status, files["config/credentials.json"].skip_reason),
                         ("skipped", "secret_path"))
        self.assertEqual((files["core/leaky.py"].status, files["core/leaky.py"].skip_reason), ("skipped", "secret_value"))
        for call in self.model.calls:
            self.assertNotIn("hunter2", call["user"])
            self.assertNotIn("AKIAABCDEFGHIJKLMNOP", call["user"])
        run = self.row(run_id)
        self.assertIn("kept out on purpose", run.answer)
        self.assertEqual((run.status, run.answer_status), ("done", "ok"))  # leaving a secret out is not a gap

    def test_a_secret_in_a_reply_is_dropped_not_kept(self):
        self.model.script = [("make", lambda system, user: "## core/store.py\n**Provides** key AKIAABCDEFGHIJKLMNOP is used.")]
        run_id, _ = self.create()
        self.work()
        self.assertNotIn("AKIAABCDEFGHIJKLMNOP", self.row(run_id).answer)
        for f in self.files_of(run_id).values():
            self.assertNotIn("AKIAABCDEFGHIJKLMNOP", f.text)


class AccessTest(ExplainBase):
    def member(self):
        from app.models import Membership, Role, User
        other, headers = self.register("member@example.com", "Member")
        with self.factory() as db:
            role = db.execute(select(Role).where(Role.project_id == self.project_id, Role.name == "Viewer")).scalar_one()
            db.add(Membership(project_id=self.project_id, user_id=other["id"], role_id=role.id))
            db.commit()
        return other

    def test_revoked_access_mid_run_fails_the_run_with_a_reason_and_sends_nothing_more(self):
        from app.models import Membership
        other = self.member()
        run_id, _ = self.create(user_id=other["id"])
        self.work(max_steps=1)
        calls = len(self.model.calls)
        with self.factory() as db:
            db.delete(db.get(Membership, (self.project_id, other["id"])))
            db.commit()
        self.work()
        run = self.row(run_id)
        self.assertEqual((run.status, run.status_reason), ("failed", "access_revoked"))
        self.assertEqual(len(self.model.calls), calls)
        with self.factory() as db:
            with self.assertRaises(engine.RunRefused):
                engine.resume_run(db, self.settings, db.get(ExplainRun, run_id))  # a revoked run cannot be resumed

    def test_a_question_run_is_its_authors_alone_and_a_walkthrough_is_shared(self):
        from fastapi import HTTPException
        other = self.member()
        question, _ = self.create("question", question="How does the engine work?")
        walkthrough, _ = self.create()
        with self.factory() as db:
            user, repo, project = self.context(db, other["id"])
            self.assertEqual(engine.find_run(db, walkthrough, user, repo).id, walkthrough)
            with self.assertRaises(HTTPException) as raised:
                engine.find_run(db, question, user, repo)
            self.assertEqual(raised.exception.status_code, 404)
            theirs = engine.list_runs(db, user, project, repo.id, "main")
            self.assertEqual([row["id"] for row in theirs], [walkthrough])
            owner, _, _ = self.context(db)
            mine = engine.list_runs(db, owner, project, repo.id, "main")
            self.assertEqual({row["id"] for row in mine}, {question, walkthrough})
            self.assertFalse(engine.may_manage(db.get(ExplainRun, walkthrough), user, project))
            self.assertTrue(engine.may_manage(db.get(ExplainRun, walkthrough), owner, project))  # the workspace owner may

    def test_the_run_view_says_who_may_manage_it(self):
        other = self.member()
        run_id, _ = self.create(user_id=other["id"])
        with self.factory() as db:
            user, repo, project = self.context(db, other["id"])
            theirs = engine.run_view(db, db.get(ExplainRun, run_id), user, project)
            owner, _, _ = self.context(db)
            ours = engine.run_view(db, db.get(ExplainRun, run_id), owner, project)
        self.assertEqual((theirs["mine"], theirs["can_manage"]), (True, True))
        self.assertEqual((ours["mine"], ours["can_manage"]), (False, True))


class CancelTest(ExplainBase):
    def cancel(self, run_id):
        with self.factory() as db:
            engine.cancel_run(db, db.get(ExplainRun, run_id))
            db.commit()

    def test_a_queued_run_is_cancelled_at_once_and_never_called(self):
        run_id, _ = self.create()
        self.cancel(run_id)
        run = self.row(run_id)
        self.assertEqual((run.status, run.cancel_requested), ("cancelled", False))
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(self.work(), 0)
        self.assertEqual(self.model.calls, [])

    def test_a_running_run_stops_at_its_next_check(self):
        run_id, _ = self.create()
        self.model.on_call = lambda model, call: self.cancel(run_id) if len(model.calls) == 1 else None
        self.work()
        run = self.row(run_id)
        self.assertEqual(run.status, "cancelled")
        self.assertIsNone(run.lease_owner)
        self.assertEqual(len(self.model.of("files")), 1)  # the step in flight finished and was kept, no other began
        self.assertEqual(self.parts_of(run_id)[0].status, "done")
        self.assertEqual(self.parts_of(run_id)[1].status, "pending")

    def test_a_run_asleep_between_tries_wakes_and_stops_at_once(self):
        run_id, _ = self.create()
        self.model.script = [("429",)]
        self.clock.on_sleep.append(lambda clock: self.cancel(run_id) if len(clock.sleeps) == 3 else None)
        self.work()
        run = self.row(run_id)
        self.assertEqual(run.status, "cancelled")
        self.assertLess(sum(self.clock.sleeps), 10)  # not the whole 20 s
        self.assertEqual(len(self.model.calls), 1)

    def test_cancelling_a_finished_run_changes_nothing(self):
        run_id, _ = self.create()
        self.work()
        self.cancel(run_id)
        self.assertEqual(self.row(run_id).status, "done")


class HeadChangeTest(ExplainBase):
    def test_a_new_commit_pauses_the_run_and_a_replan_reuses_what_is_unchanged(self):
        run_id, _ = self.create()
        self.work(max_steps=1)  # the first step is done and its notes are saved
        saved = {path for path, f in self.files_of(run_id).items() if f.status == "done"}
        self.assertTrue(saved)
        ExplainGitHub.FILES = {**self.files, "docs/README.md": "# Docs\nA different guide now.\n"}
        ExplainGitHub.HEAD = HEAD_B
        self.sync()
        self.work()
        run = self.row(run_id)
        self.assertEqual((run.status, run.status_reason), ("paused", "index_changed"))
        before = len(self.model.of("files"))
        with self.factory() as db:
            with self.assertRaises(engine.RunRefused) as raised:
                engine.resume_run(db, self.settings, db.get(ExplainRun, run_id))
        self.assertEqual(raised.exception.reason, "index_changed")
        with self.factory() as db:
            engine.resume_run(db, self.settings, db.get(ExplainRun, run_id), replan=True)
            db.commit()
        self.work()
        run = self.row(run_id)
        self.assertEqual((run.status, run.head_sha), ("done", HEAD_B))
        files = self.files_of(run_id)
        self.assertTrue(all(files[path].status == "reused" for path in saved))  # nothing the first step read was read again
        asked = [path for call in self.model.of("files")[before:] for path in self.model.files_in(call)]
        self.assertTrue(not set(asked) & saved, asked)
        self.assertIn("docs/README.md", asked)  # the changed file was read on the new commit


class RetentionTest(ExplainBase):
    def test_old_runs_stale_active_runs_and_unused_explanations_go_and_fresh_ones_stay(self):
        old, _ = self.create()
        self.work()
        fresh, _ = self.create(fresh=True)
        stuck, _ = self.create("question", question="How does calibrate_flux_capacitor work?")
        at = self.clock.now()
        with self.factory() as db:
            db.execute(update(ExplainRun).where(ExplainRun.id == old).values(created_at=at - timedelta(days=91)))
            db.execute(update(ExplainRun).where(ExplainRun.id == stuck).values(updated_at=at - timedelta(days=8)))
            rows = db.execute(select(FileExplanation)).scalars().all()
            self.assertGreater(len(rows), 3)
            rows[0].last_used_at = at - timedelta(days=121)  # unused for four months
            rows[1].created_at = at - timedelta(days=15)  # no branch holds this version of the file
            rows[1].content_hash = "f" * 40
            rows[2].created_at = at - timedelta(days=1)  # new, and its hash is unknown too: too young to be an orphan
            rows[2].content_hash = "e" * 40
            doomed, orphan, young, kept = rows[0].path, rows[1].path, rows[2].path, rows[3].path
            db.commit()
        parts_before = self.scalar(select(func.count()).select_from(ExplainPart).where(ExplainPart.run_id == old))
        self.assertGreater(parts_before, 0)
        counts = retention.purge(self.factory, at)
        self.assertEqual(counts["explain_runs"], 2)  # the old one and the stuck one
        self.assertEqual(counts["file_explanations"], 2)
        with self.factory() as db:
            self.assertIsNone(db.get(ExplainRun, old))
            self.assertIsNone(db.get(ExplainRun, stuck))
            self.assertIsNotNone(db.get(ExplainRun, fresh))
            self.assertEqual(db.execute(select(func.count()).select_from(ExplainPart).where(ExplainPart.run_id == old)).scalar_one(), 0)
            self.assertEqual(db.execute(select(func.count()).select_from(ExplainRunFile).where(ExplainRunFile.run_id == old)).scalar_one(), 0)
            left = {row.path for row in db.execute(select(FileExplanation)).scalars()}
        self.assertNotIn(doomed, left)
        self.assertNotIn(orphan, left)
        self.assertIn(young, left)
        self.assertIn(kept, left)

    def test_a_second_purge_deletes_nothing_more(self):
        self.create()
        self.work()
        retention.purge(self.factory, self.clock.now())
        again = retention.purge(self.factory, self.clock.now())
        self.assertEqual((again["explain_runs"], again["file_explanations"]), (0, 0))


class DedupeTest(ExplainBase):
    def test_an_identical_finished_run_is_handed_back_unless_fresh(self):
        first, _ = self.create("question", question="How does calibrate_flux_capacitor work?")
        self.work()
        self.assertEqual(self.row(first).answer_status, "ok")
        again, outcome = self.create("question", question="  how does   CALIBRATE_flux_CAPACITOR work? ")
        self.assertEqual((again, outcome), (first, "reused"))
        other, outcome = self.create("question", question="How does calibrate_flux_capacitor work?", fresh=True)
        self.assertEqual(outcome, "created")
        self.assertNotEqual(other, first)

    def test_an_identical_active_walkthrough_is_joined_even_by_someone_else(self):
        from app.models import Membership, Role
        other, _ = self.register("member@example.com", "Member")
        with self.factory() as db:
            role = db.execute(select(Role).where(Role.project_id == self.project_id, Role.name == "Viewer")).scalar_one()
            db.add(Membership(project_id=self.project_id, user_id=other["id"], role_id=role.id))
            db.commit()
        first, _ = self.create()
        again, outcome = self.create(user_id=other["id"])
        self.assertEqual((again, outcome), (first, "joined"))
        self.assertEqual(self.scalar(select(func.count()).select_from(ExplainRun)), 1)

    def test_a_degraded_run_is_not_handed_back(self):
        self.model.script = [("429",)] * 4
        first, _ = self.create()
        self.work()
        self.assertEqual(self.row(first).answer_status, "partial")
        again, outcome = self.create()
        self.assertEqual(outcome, "created")

    def test_a_third_active_run_is_refused(self):
        self.create("question", question="How does calibrate_flux_capacitor work?")
        self.create("question", question="How does store_step1 work?")
        with self.assertRaises(engine.RunRefused) as raised:
            self.create("question", question="How does auth_step2 work?")
        self.assertEqual((raised.exception.status, raised.exception.reason), (429, "too_many_runs"))
        self.assertEqual(raised.exception.as_http().status_code, 429)

    def test_a_run_of_another_commit_is_not_the_same_run(self):
        first, _ = self.create("question", question="How does calibrate_flux_capacitor work?")
        self.work()
        ExplainGitHub.HEAD = HEAD_B
        self.sync()
        again, outcome = self.create("question", question="How does calibrate_flux_capacitor work?")
        self.assertEqual(outcome, "created")


class EstimateTest(ExplainBase):
    def test_the_estimate_counts_steps_calls_tokens_and_minutes_without_a_model_call(self):
        estimate = self.estimate()
        self.assertEqual(self.model.calls, [])
        self.assertEqual((estimate["files"], estimate["readable"], estimate["skipped"], estimate["reused"]), (8, 7, 1, 0))
        self.assertEqual(estimate["steps"], estimate["file_steps"] + estimate["reduce_steps"])
        self.assertEqual(estimate["calls"], estimate["steps"])
        self.assertGreater(estimate["tokens"], 0)
        route = estimate["routes"][0]
        self.assertEqual((route["provider"], route["tpm"]), ("groq", 7000))
        self.assertGreater(route["minutes"], 0)
        self.assertEqual(estimate["minutes"], route["minutes"])
        self.assertIsNone(estimate["blocked"])

    def test_the_estimate_matches_what_the_run_then_does(self):
        estimate = self.estimate()
        run_id, _ = self.create()
        self.work()
        self.assertEqual(self.row(run_id).calls, estimate["calls"])

    def test_an_estimate_for_an_empty_scope_says_the_branch_is_not_indexed_there(self):
        estimate = self.estimate(scope=["no/such/folder"])
        self.assertEqual(estimate["blocked"]["reason"], "not_synced")
        with self.assertRaises(engine.RunRefused) as raised:
            self.create(scope=["no/such/folder"])
        self.assertEqual((raised.exception.status, raised.exception.reason), (409, "not_synced"))

    def test_a_scope_narrows_the_files_and_a_cap_limits_a_walkthrough_to_n_of_m(self):
        estimate = self.estimate(scope=["core"])
        self.assertEqual(estimate["files"], 4)  # engine, store, cache and the file with a secret in it
        capped = self.estimate(max_files=3)
        self.assertEqual((capped["files"], capped["limited"], capped["of"]), (3, True, 8))
        run_id, _ = self.create(max_files=3)
        self.work()
        self.assertIn("limited to 3 of 8 files in scope", self.row(run_id).answer)

    def test_a_guide_puts_its_reading_order_first(self):
        from app.models import RepoGuide
        with self.factory() as db:
            guide = db.get(RepoGuide, (self.repo_id, "main"))
            guide.reading_json = json.dumps([{"path": "web/ui.py", "reason": "start here"}])
            db.commit()
        run_id, _ = self.create()
        files = self.files_of(run_id)
        self.assertEqual(files["web/ui.py"].seq, 1)

    def test_more_than_the_step_limit_is_refused(self):
        with patch("app.explain_runs.MAX_STEPS", 2):
            estimate = self.estimate()
        self.assertEqual(estimate["blocked"]["reason"], "too_many_steps")


class ViewTest(ExplainBase):
    def test_the_view_returns_only_what_changed_after_a_revision(self):
        run_id, _ = self.create()
        first = self.view(run_id)
        self.assertEqual(len(first["files"]), 8)
        self.assertEqual(len(first["parts"]), 2)
        self.assertEqual(first["status"], "queued")
        self.assertEqual(first["progress"]["phase"], "queued")
        self.work(max_steps=1)
        later = self.view(run_id, after_rev=first["rev"])
        self.assertEqual(later["rev"], self.row(run_id).rev)
        done = [f["path"] for f in later["files"]]
        self.assertTrue(done)
        self.assertLess(len(done), 8)  # only the first step's files
        self.assertTrue(all(f["status"] == "done" and f["text"] for f in later["files"]))
        self.assertEqual({p["seq"] for p in later["parts"]}, {1})
        self.assertEqual(self.view(run_id, after_rev=later["rev"])["files"], [])
        self.assertNotIn("answer", later)

    def test_a_finished_run_carries_its_answer_and_result_and_progress_is_complete(self):
        run_id, _ = self.create()
        self.work()
        view = self.view(run_id)
        self.assertEqual((view["status"], view["answer_status"]), ("done", "ok"))
        self.assertIn("Here is the answer", view["answer"])
        self.assertEqual(view["result"]["explain"]["run_id"], run_id)
        self.assertEqual(view["progress"]["percent"], 100)
        self.assertIsNone(view["progress"]["current"])
        self.assertEqual(view["progress"]["phase"], "finished")
        row = next(f for f in view["files"] if f["path"] == "core/store.py")
        self.assertEqual((row["status"], row["role"], row["source"]), ("done", "scope", "model"))
        self.assertEqual({k for k in view}, {
            "id", "repository_id", "branch", "head_sha", "mode", "question", "scope", "max_files", "status", "status_reason",
            "wait_reason", "not_before", "cancel_requested", "rev", "mine", "can_manage", "created_at", "started_at",
            "finished_at", "updated_at", "error", "resumes", "tokens", "calls", "provider", "estimate", "selection",
            "progress", "parts", "files", "answer", "answer_status", "result"})

    def test_the_view_can_leave_out_the_note_text(self):
        run_id, _ = self.create()
        self.work()
        with self.factory() as db:
            user, _, project = self.context(db)
            view = engine.run_view(db, db.get(ExplainRun, run_id), user, project, include_text=False)
        self.assertTrue(all("text" not in f for f in view["files"]))

    def test_a_waiting_run_shows_its_reason_and_when_it_tries_again(self):
        run_id, _ = self.create()
        self.model.script = [("429",)]
        seen = []
        self.clock.on_sleep.append(lambda clock: seen.append(self.view(run_id)) if len(clock.sleeps) == 2 else None)
        self.work()
        view = seen[0]
        self.assertEqual((view["status"], view["status_reason"]), ("waiting", "rate_limited"))
        self.assertIn("retry in 20 s", view["wait_reason"])
        self.assertIsNotNone(view["not_before"])
        self.assertEqual(view["progress"]["current"]["attempts"], 1)
        self.assertEqual(view["progress"]["current"]["seq"], 1)


class QuestionLogTest(ExplainBase):
    def test_a_finished_question_run_is_logged_like_an_asked_question_and_kept_for_later(self):
        from test_questions import COVERAGE_KEYS, TRACE_KEYS
        run_id, _ = self.create("question", question="How does calibrate_flux_capacitor work?")
        self.work()
        run = self.row(run_id)
        result = json.loads(run.result_json)
        self.assertEqual(len(result["question_id"]), 36)
        self.assertEqual(set(result["trace"]), TRACE_KEYS | {"run_id"})
        self.assertEqual(result["trace"]["run_id"], run_id)
        self.assertEqual((result["trace"]["depth"], result["trace"]["routed"]), ("very_high", "ai"))
        self.assertEqual(result["trace"]["coverage"], result["coverage"])
        self.assertEqual(set(result["coverage"]), COVERAGE_KEYS)
        self.assertEqual(result["trace"]["tokens"], run.tokens)
        listed = self.client.get(f"/repositories/{self.repo_id}/questions", headers=self.owner_headers, params={"branch": "main"}).json()
        self.assertEqual(listed["questions"][0]["id"], result["question_id"])
        self.assertEqual(listed["questions"][0]["depth"], "very_high")
        with self.factory() as db:
            row = db.get(QuestionLog, result["question_id"])
            self.assertEqual(json.loads(row.trace_json)["run_id"], run_id)
        self.assertEqual(self.scalar(select(func.count()).select_from(AnswerCache)), 1)  # a clean answer is saved

    def test_a_degraded_question_run_is_logged_but_never_cached(self):
        self.model.skip = {"core/store.py"}  # a neighbour the model never writes about, even when asked again
        run_id, _ = self.create("question", question="How does calibrate_flux_capacitor work?", max_files=4)
        self.work()
        run = self.row(run_id)
        self.assertEqual(run.answer_status, "partial")
        self.assertEqual(self.scalar(select(func.count()).select_from(AnswerCache)), 0)
        self.assertEqual(self.scalar(select(func.count()).select_from(QuestionLog)), 1)

    def test_a_walkthrough_is_not_a_question(self):
        self.create()
        self.work()
        self.assertEqual(self.scalar(select(func.count()).select_from(QuestionLog)), 0)

    def test_the_search_hint_widens_the_question_run_search(self):
        run_id, _ = self.create("question", question="Tell me how routes get stored")
        self.assertTrue(self.model.of("hint"))
        self.assertTrue(json.loads(self.row(run_id).selection_json)["query_hint"])


class ParsingTest(unittest.TestCase):
    paths = ["core/engine.py", "core/store.py"]

    def test_sections_split_on_path_headings_and_ignore_other_headings(self):
        text = ("## core/engine.py\n**Provides** the engine.\n### Key parts\n- run\n\n"
                "## `core/store.py` [S2]\n**Provides** storage.\n")
        found = engine.parse_sections(text, self.paths)
        self.assertEqual(set(found), set(self.paths))
        self.assertIn("### Key parts", found["core/engine.py"])
        self.assertEqual(found["core/store.py"], "**Provides** storage.")

    def test_a_heading_may_be_bold_or_name_only_the_file_and_a_lone_file_may_have_none(self):
        found = engine.parse_sections("## **store.py**:\nStorage.\n", self.paths)
        self.assertEqual(found, {"core/store.py": "Storage."})
        self.assertEqual(engine.parse_sections("Just text.", ["core/store.py"]), {"core/store.py": "Just text."})
        self.assertEqual(engine.parse_sections("Just text.", self.paths), {})
        self.assertEqual(engine.parse_sections("## core/other.py\nText.", self.paths), {})

    def test_line_references_that_cannot_be_true_are_removed(self):
        lines = {"core/engine.py": 20}
        text = "Runs `core/engine.py:L3-L9`, see (core/engine.py:L40-L50), and `lib/gone.py:L1-L2` (core/engine.py:L7)."
        cleaned, changed = engine.check_line_refs(text, lines)
        self.assertIn("core/engine.py:L3-L9", cleaned)
        self.assertIn("core/engine.py:L7", cleaned)
        self.assertNotIn("L40", cleaned)
        self.assertIn("(core/engine.py)", cleaned)  # a known file with lines outside it keeps its name
        self.assertNotIn("gone", cleaned)
        self.assertEqual(changed, 2)
        self.assertEqual(engine.check_line_refs("host.example:8080", {})[0], "host.example:8080")  # not a reference

    def test_a_note_carries_its_own_label_once_at_the_end_of_its_first_line(self):
        note = engine.with_label("**Provides** x [S9]. Also [S3]\n- a [S1]", "S4")
        self.assertEqual(note, "**Provides** x. Also [S4]\n- a")
        self.assertEqual(engine.with_label(note, "S4"), note)
        self.assertEqual(engine.strip_labels(note), "**Provides** x. Also\n- a")

    def test_the_run_key_ignores_spacing_case_and_scope_order(self):
        one = engine.run_key("question", "How does X work?", ["b", "a"], 40, "sha", "p")
        self.assertEqual(one, engine.run_key("question", "  how does   x WORK? ", ["a", "b"], 40, "sha", "p"))
        self.assertNotEqual(one, engine.run_key("question", "How does X work?", ["a", "b"], 41, "sha", "p"))
        self.assertNotEqual(one, engine.run_key("question", "How does X work?", ["a", "b"], 40, "other", "p"))


class PackingUnitTest(unittest.TestCase):
    routes = [engine.RouteInfo("groq", "Groq", 7000, 7000, 30, 500)]

    def block(self, name, chars, group="a"):
        return engine.Block(name, group, "S1", 10, chars, 100, [(1, 10, chars - 100, True)], "h")

    def test_files_fill_a_step_up_to_eight_and_up_to_the_room(self):
        blocks = [self.block(f"f{i}.py", 400) for i in range(20)]
        parts = engine.pack([("a", blocks)], 3000, self.routes, "walkthrough")
        self.assertTrue(all(len(p.items) <= 8 for p in parts))
        self.assertEqual(sum(len(p.items) for p in parts), 20)
        wide = engine.pack([("a", [self.block(f"g{i}.py", 6000) for i in range(6)])], 3000, self.routes, "walkthrough")
        self.assertTrue(all(len(p.items) <= 2 for p in wide))  # six thousand characters apiece leave room for two

    def test_a_small_leftover_takes_on_the_next_small_folder_but_not_a_big_one(self):
        small = [("a", [self.block("a1.py", 300)]), ("b", [self.block("b1.py", 300, "b")])]
        self.assertEqual(len(engine.pack(small, 3000, self.routes, "walkthrough")), 1)
        big = [("a", [self.block("a1.py", 300)]), ("b", [self.block(f"b{i}.py", 6000, "b") for i in range(3)])]
        parts = engine.pack(big, 3000, self.routes, "walkthrough")
        self.assertEqual(parts[0].items, [{"path": "a1.py", "start": 1, "end": 10}])

    def test_the_smallest_route_decides(self):
        tiny = [engine.RouteInfo("groq", "Groq", 7000, 7000, 30, 500), engine.RouteInfo("gemini", "Gemini", 250000, 250000, 10, 1100)]
        self.assertEqual(engine.step_room(tiny, 3000, 2, "walkthrough"),
                         engine.step_room(tiny[:1], 3000, 2, "walkthrough"))
        self.assertLess(engine.step_room(tiny, 3000, 8, "walkthrough"), engine.step_room(tiny, 3000, 1, "walkthrough"))
        self.assertLessEqual(engine.step_room([engine.RouteInfo("big", "Big", 10**7, 0, 0, 0)], 0, 1, "question"), engine.MAX_STEP_CHARS)

    def test_a_fold_that_cannot_shrink_is_forced_to_pair_up(self):
        nodes = [engine.Node({}, "a", 5000) for _ in range(6)]
        groups = engine.next_level(nodes, 5000, first=False)
        self.assertEqual([len(g) for g in groups], [2, 2, 2])
        self.assertEqual(len(engine.next_level(nodes, 5000, first=True)), 6)  # the first level folds by folder only


class WorkerPoolTest(ExplainBase):
    settings_extra = {"explain_worker": True, "explain_threads": 2}

    def test_the_lifespan_starts_threads_that_finish_a_run_and_stops_them(self):
        with patch("app.retention.purge") as purge, TestClient(self.app) as client:
            pool = self.app.state.explain_pool
            self.assertIsNotNone(pool)
            self.assertEqual(pool.alive(), 2)
            run_id, _ = self.create()
            worker.wake(self.app)
            import time as real
            deadline = real.monotonic() + 20
            while real.monotonic() < deadline and self.row(run_id).status not in ("done", "partial", "failed"):
                real.sleep(0.05)
            self.assertEqual(self.row(run_id).status, "done")
            self.assertEqual(purge.call_count, 1)  # the first thread cleans old rows when it starts
            threads = list(pool.threads)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertIsNone(self.app.state.explain_pool)

    def test_a_dead_thread_is_revived_when_a_run_is_looked_at(self):
        with TestClient(self.app):
            pool = self.app.state.explain_pool
            dead = pool.threads[0]
            pool.stop.set()
            pool.wake()
            dead.join(2)
            self.assertFalse(dead.is_alive())
            pool.stop.clear()
            worker.ensure_running(self.app)
            self.assertEqual(pool.alive(), 2)
            self.assertIsNot(pool.threads[0], dead)

    def test_with_the_worker_off_nothing_starts_and_the_helpers_do_nothing(self):
        quiet = create_app(Settings(self.db_url, SECRET, groq_api_key=GROQ_KEY))
        try:
            with TestClient(quiet):
                self.assertIsNone(quiet.state.explain_pool)
                worker.ensure_running(quiet)
                worker.wake(quiet)
        finally:
            quiet.state.engine.dispose()
        self.assertFalse(Settings(self.db_url, SECRET).explain_worker)


class SchemaTest(ExplainBase):
    tables = ("explain_runs", "explain_parts", "explain_run_files", "file_explanations")

    def test_the_four_tables_and_their_indexes_exist_and_a_database_from_before_gets_them_at_start(self):
        from sqlalchemy import inspect
        from app.database import Base
        from app.main import add_missing_columns
        engine_ = self.app.state.engine
        inspector = inspect(engine_)
        self.assertTrue(all(inspector.has_table(name) for name in self.tables))
        self.assertTrue({"ix_explain_status_due", "ix_explain_repo_branch_user"} <= {i["name"] for i in inspector.get_indexes("explain_runs")})
        for name in ("explain_run_files", "explain_parts", "explain_runs", "file_explanations"):  # a database from before this work
            Base.metadata.tables[name].drop(engine_)
        self.assertFalse(inspect(engine_).has_table("explain_runs"))
        add_missing_columns(engine_)  # needs nothing for new tables
        later = create_app(self.settings)  # create_all builds what is missing
        try:
            self.assertTrue(all(inspect(later.state.engine).has_table(name) for name in self.tables))
        finally:
            later.state.engine.dispose()

    def test_a_run_row_needs_only_the_columns_without_defaults(self):
        run_id, _ = self.create()
        row = self.row(run_id)
        self.assertEqual((row.status, row.rev >= 1, row.resumes, row.cancel_requested, row.priority), ("queued", True, 0, False, 1))
        question, _ = self.create("question", question="How does calibrate_flux_capacitor work?")
        self.assertEqual(self.row(question).priority, 0)  # questions go first


if __name__ == "__main__":
    unittest.main()
