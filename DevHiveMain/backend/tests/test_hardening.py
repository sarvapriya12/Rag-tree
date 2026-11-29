"""WP-B13, platform hardening: old rows are deleted, usage is counted without a race, the history query stays
small, the answer cache key knows the retrieval settings, audit paging does not lose rows, and a sync warms the
search features of its branch.

Every test here fails on the behaviour it replaces (the build log lists the mutation runs).
"""

import os
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from sqlalchemy import func, inspect, select, text
from app import answer_cache, rag, retention, scheduler, sync_jobs, usage
from app.models import (AnswerCache, AuditEvent, BranchSnapshot, CommitRecord, FileChunk, MemoryChunk, LLMUsage,
                        PasswordResetUse, QuestionLog, SessionToken, WeeklySyncRun)
from app.routes.memory import branch_history
from test_ai_policy import Outside, PolicyBase, QUESTION
from test_insights import InsightGitHub

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)


def days(count: int) -> datetime:
    return NOW - timedelta(days=count)


class HardeningBase(PolicyBase):
    """PolicyBase: an owner, a synced repository on `main`, a few other people."""

    def count(self, model, *where) -> int:
        with self.app.state.session_factory() as db:
            return db.scalar(select(func.count()).select_from(model).where(*where))

    def ids(self, model, column) -> set:
        with self.app.state.session_factory() as db:
            return set(db.scalars(select(column)))


class RetentionTest(HardeningBase):
    def seed(self):
        with self.app.state.session_factory() as db:
            db.add_all([
                SessionToken(id="tok-old", user_id=self.owner["id"], token_hash="a" * 64, expires_at=days(1), created_at=days(30)),
                SessionToken(id="tok-live", user_id=self.owner["id"], token_hash="b" * 64, expires_at=NOW + timedelta(days=1)),
                PasswordResetUse(token_hash="r-old", user_id=self.owner["id"], used_at=days(31)),
                PasswordResetUse(token_hash="r-new", user_id=self.owner["id"], used_at=days(29)),
                AuditEvent(id="audit-old", project_id=self.project_id, action="x", target="t", allowed=True, created_at=days(400)),
                AuditEvent(id="audit-new", project_id=self.project_id, action="x", target="t", allowed=True, created_at=days(364)),
                WeeklySyncRun(week=days(200).date().isoformat(), lease_owner="o", lease_until=days(200)),
                WeeklySyncRun(week=days(170).date().isoformat(), lease_owner="o", lease_until=days(170)),
            ])
            for name, age in (("q-old", 100), ("q-new", 80), ("q-edge-in", 89), ("q-edge-out", 91)):
                db.add(QuestionLog(id=name, user_id=self.owner["id"], project_id=self.project_id, repository_id=self.repo_id,
                                   branch="main", question="why?", depth="low", intent="explain", routed="ai",
                                   llm_status="ok", created_at=days(age)))
            head = db.get(BranchSnapshot, (self.repo_id, "main")).head_sha
            db.add_all([
                AnswerCache(key="c-old", repository_id=self.repo_id, branch="main", head_sha=head, payload="{}", created_at=days(15)),
                AnswerCache(key="c-new", repository_id=self.repo_id, branch="main", head_sha=head, payload="{}", created_at=days(13)),
                AnswerCache(key="c-stale-commit", repository_id=self.repo_id, branch="main", head_sha="0" * 40, payload="{}",
                            created_at=days(1)),
                AnswerCache(key="c-unsynced-branch", repository_id=self.repo_id, branch="dev", head_sha="0" * 40, payload="{}",
                            created_at=days(1)),
            ])
            db.commit()

    def test_expired_rows_are_deleted_and_fresh_ones_stay(self):
        self.seed()
        with self.assertLogs("devhive.scheduler", "INFO") as logged:
            counts = retention.purge(self.app.state.session_factory, NOW)
        self.assertEqual(counts, {"session_tokens": 1, "password_reset_uses": 1, "audit_events": 1, "question_log": 2,
                                  "weekly_sync_runs": 1, "answer_cache": 2, "explain_runs": 0, "file_explanations": 0})  # explain tables: test_explain_runs
        self.assertEqual(len([line for line in logged.output if "Retention purge" in line]), 1)  # one INFO line
        self.assertIn("question_log=2", logged.output[-1])
        self.assertNotIn("tok-old", self.ids(SessionToken, SessionToken.id))
        self.assertIn("tok-live", self.ids(SessionToken, SessionToken.id))
        self.assertEqual(self.ids(PasswordResetUse, PasswordResetUse.token_hash), {"r-new"})
        self.assertNotIn("audit-old", self.ids(AuditEvent, AuditEvent.id))
        self.assertIn("audit-new", self.ids(AuditEvent, AuditEvent.id))
        self.assertEqual(self.ids(QuestionLog, QuestionLog.id), {"q-new", "q-edge-in"})  # 90 days, not 89 and not 91
        self.assertEqual(len(self.ids(WeeklySyncRun, WeeklySyncRun.week)), 1)
        self.assertEqual(self.ids(AnswerCache, AnswerCache.key), {"c-new", "c-unsynced-branch"})

    def test_a_second_purge_deletes_nothing_more(self):
        self.seed()
        retention.purge(self.app.state.session_factory, NOW)
        again = retention.purge(self.app.state.session_factory, NOW)
        self.assertEqual(sum(again.values()), 0)

    def test_a_table_that_fails_does_not_stop_the_others(self):
        self.seed()
        broken = {"audit_events": text("DELETE FROM no_such_table"),
                  "question_log": retention._statements(NOW)["question_log"]}
        with patch("app.retention._statements", return_value=broken), self.assertLogs("devhive.scheduler", "ERROR"):
            counts = retention.purge(self.app.state.session_factory, NOW)
        self.assertEqual(counts, {"audit_events": 0, "question_log": 2})
        self.assertEqual(self.ids(QuestionLog, QuestionLog.id), {"q-new", "q-edge-in"})
        self.assertIn("audit-old", self.ids(AuditEvent, AuditEvent.id))

    def test_the_limits_are_the_documented_ones(self):
        self.assertEqual((retention.PASSWORD_RESET_AGE, retention.AUDIT_AGE, retention.QUESTION_LOG_AGE,
                          retention.WEEKLY_RUN_AGE, retention.ANSWER_CACHE_AGE),
                         (timedelta(days=30), timedelta(days=365), timedelta(days=90), timedelta(days=180),
                          answer_cache.MAX_AGE))


class LoopStop:
    """Stands in for the stop Event: lets the loop run `rounds` times and records each wait."""
    def __init__(self, rounds):
        self.rounds, self.waits = rounds, 0

    def is_set(self):
        return self.waits >= self.rounds

    def wait(self, seconds):
        self.waits += 1


class SchedulerLoopTest(unittest.TestCase):
    def run_loop(self, minutes_between, rounds, purge):
        times = iter(NOW + timedelta(minutes=minutes_between * i) for i in range(rounds))
        with patch("app.scheduler.retention.purge", purge), patch("app.scheduler.run_due_sync") as weekly:
            scheduler.weekly_sync_loop(LoopStop(rounds), MagicMock(), MagicMock(), clock=lambda: next(times))
        return weekly

    def test_purge_runs_at_start_and_then_once_every_24_hours(self):
        purge = MagicMock()
        weekly = self.run_loop(minutes_between=60, rounds=50, purge=purge)  # 50 checks, an hour apart
        self.assertEqual([call.args[1] for call in purge.call_args_list],
                         [NOW, NOW + timedelta(hours=24), NOW + timedelta(hours=48)])
        self.assertEqual(weekly.call_count, 50)  # the weekly check is unchanged: every round

    def test_a_purge_that_fails_is_logged_and_the_loop_goes_on(self):
        purge = MagicMock(side_effect=RuntimeError("database is locked"))
        with self.assertLogs("app.scheduler", "ERROR"):
            weekly = self.run_loop(minutes_between=1, rounds=5, purge=purge)
        self.assertEqual(purge.call_count, 1)  # not retried every minute
        self.assertEqual(weekly.call_count, 5)


class UsageTest(HardeningBase):
    def usage_rows(self):
        with self.app.state.session_factory() as db:
            return {(row.provider): (row.tokens, row.calls) for row in db.scalars(select(LLMUsage).where(
                LLMUsage.project_id == self.project_id, LLMUsage.day == usage.today()))}

    def test_two_first_calls_of_the_day_that_overlap_add_up(self):
        factory = self.app.state.session_factory
        first, second = factory(), factory()
        failures, finished = [], threading.Event()

        def other():
            try:
                usage.record(second, self.project_id, {"groq": {"tokens": 70, "calls": 2}})
                second.commit()
            except Exception as exc:
                failures.append(exc)
            finished.set()

        usage.record(first, self.project_id, {"groq": {"tokens": 30, "calls": 1}})  # nothing committed yet
        thread = threading.Thread(target=other, daemon=True)
        thread.start()
        finished.wait(0.7)  # the second answer reaches its own record() while the first is still open
        first.commit()
        thread.join(20)
        first.close()
        second.close()
        self.assertEqual(failures, [])  # the old read-then-insert made one of these an IntegrityError
        self.assertEqual(self.usage_rows(), {"groq": (100, 3)})

    def test_many_answers_at_once_lose_nothing(self):
        factory, failures = self.app.state.session_factory, []
        barrier = threading.Barrier(6)

        def one():
            barrier.wait()
            try:
                with factory() as db:
                    usage.record(db, self.project_id, {"groq": {"tokens": 10, "calls": 1}, "gemini": {"tokens": 5, "calls": 1}})
                    db.commit()
            except Exception as exc:
                failures.append(exc)

        threads = [threading.Thread(target=one, daemon=True) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(failures, [])
        self.assertEqual(self.usage_rows(), {"groq": (60, 6), "gemini": (30, 6)})

    def test_a_later_call_adds_to_the_row_and_zero_calls_add_nothing(self):
        with self.app.state.session_factory() as db:
            usage.record(db, self.project_id, {"groq": {"tokens": 10, "calls": 1}, "gemini": {"tokens": 99, "calls": 0}})
            db.commit()
            usage.record(db, self.project_id, {"groq": {"tokens": 5, "calls": 1}})
            self.assertEqual(usage.used_today(db, self.project_id), {"groq": {"tokens": 15, "calls": 2}})  # before the commit
            db.commit()
        self.assertEqual(self.usage_rows(), {"groq": (15, 2)})


class BranchHistoryTest(HardeningBase):
    def seed(self, count):
        with self.app.state.session_factory() as db:
            db.execute(CommitRecord.__table__.delete())
            db.add_all(CommitRecord(repository_id=self.repo_id, branch="main", sha=f"{i:040d}", author="Alice",
                                    committed_at=f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z", message=f"commit {i}",
                                    files_json="[]", diff_summary="d" * 12000) for i in range(count))
            db.add(CommitRecord(repository_id=self.repo_id, branch="main", sha="f" * 40, author="Bob", committed_at=None,
                                message="undated", files_json="[]", diff_summary=""))
            db.commit()

    def test_at_most_500_commits_newest_first_and_the_diff_text_is_not_loaded(self):
        self.seed(600)
        with self.app.state.session_factory() as db:
            rows, _, _ = branch_history(db, self.repo_id, "main")
            self.assertEqual(len(rows), 500)
            self.assertEqual([c.message for c, _ in rows[:3]], ["commit 599", "commit 598", "commit 597"])
            stamps = [c.committed_at for c, _ in rows]
            self.assertEqual(stamps, sorted(stamps, reverse=True))
            self.assertNotIn("undated", [c.message for c, _ in rows])  # undated commits sort last, past the 500
            for commit, _ in rows:
                self.assertIn("diff_summary", inspect(commit).unloaded)

    def test_a_short_history_keeps_every_commit_with_the_undated_one_last(self):
        self.seed(3)
        with self.app.state.session_factory() as db:
            rows, tcc, authors = branch_history(db, self.repo_id, "main")
        self.assertEqual([c.message for c, _ in rows], ["commit 2", "commit 1", "commit 0", "undated"])
        self.assertEqual((tcc, set(authors)), ({}, {"Alice", "Bob"}))


class CacheKeyTest(HardeningBase):
    def test_the_key_holds_the_retrieval_settings(self):
        from app.config import Settings
        base = dict(repo_id="r", branch="main", sha="s", scope=[], depth="low", question="why?", rights=7)

        def key(**options):
            return answer_cache.make_key(**base, retrieval=answer_cache.retrieval_setting(Settings("sqlite://", "x" * 32, **options)))

        self.assertEqual(key(), key())
        self.assertNotEqual(key(), key(query_expansion="symbols"))
        self.assertNotEqual(key(), key(rerank_model="cross-encoder/some-model"))
        self.assertNotEqual(key(rerank_model="a"), key(rerank_model="b"))

    def asked(self, client):
        with Outside() as outside:
            reply = self.chat(client=client)
        return reply, len(outside.urls)

    def test_an_answer_is_not_served_after_query_expansion_changes(self):
        plain, plain_client = self.app, self.client
        symbols, symbols_client = self.make_app(query_expansion="symbols", **self.options)
        first, sent = self.asked(plain_client)
        self.assertEqual((first["llm_status"], sent, first.get("cached")), ("ok", 1, None))
        again, sent = self.asked(plain_client)  # same setting: the saved answer
        self.assertEqual((sent, again.get("cached")), (0, True))
        other, sent = self.asked(symbols_client)  # another retrieval setting: a new answer, a new row
        self.assertEqual((sent, other.get("cached")), (1, None))
        self.assertEqual(self.count(AnswerCache), 2)

    def test_an_answer_is_not_served_after_the_reranker_changes(self):
        _, reranked_client = self.make_app(rerank_model="some/reranker", **self.options)
        first, sent = self.chat_low(self.client)  # depth low never loads the reranker, so nothing is downloaded here
        self.assertEqual(sent, 1)
        again, sent = self.chat_low(self.client)
        self.assertEqual((sent, again.get("cached")), (0, True))
        other, sent = self.chat_low(reranked_client)
        self.assertEqual((sent, other.get("cached")), (1, None))
        self.assertEqual(self.count(AnswerCache), 2)

    def chat_low(self, client):
        with Outside() as outside:
            reply = self.chat(client=client, depth="low")
        return reply, len(outside.urls)

    def test_storing_an_answer_no_longer_runs_a_purge(self):
        with self.app.state.session_factory() as db:
            db.add(AnswerCache(key="old", repository_id=self.repo_id, branch="main", head_sha="0" * 40, payload="{}",
                               created_at=datetime.now(timezone.utc) - timedelta(days=30)))
            db.commit()
            answer_cache.store(db, "new", self.repo_id, "main", db.get(BranchSnapshot, (self.repo_id, "main")).head_sha, {"a": 1})
            db.commit()
        self.assertEqual(self.ids(AnswerCache, AnswerCache.key), {"old", "new"})  # only retention removes it


class AuditPagingTest(HardeningBase):
    def seed(self, same, other):
        stamp = datetime(2031, 1, 1, tzinfo=timezone.utc)
        with self.app.state.session_factory() as db:
            db.add_all(AuditEvent(project_id=self.project_id, action="tie", target=str(i), allowed=True, created_at=stamp)
                       for i in range(same))
            db.add_all(AuditEvent(project_id=self.project_id, action="later", target=str(i), allowed=True,
                                  created_at=stamp + timedelta(seconds=i + 1)) for i in range(other))
            db.commit()

    def page(self, **params):
        reply = self.client.get(f"/projects/{self.project_id}/audit", headers=self.owner_h, params=params)
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()

    def walk(self, size):
        rows, cursor, pages = [], {}, 0
        while True:
            page = self.page(limit=size, **cursor)
            pages += 1
            if not page:
                return rows, pages
            rows += page
            cursor = {"before": page[-1]["created_at"], "before_id": page[-1]["id"]}

    def test_rows_that_share_a_timestamp_across_a_page_boundary_are_neither_lost_nor_repeated(self):
        self.seed(same=23, other=4)
        with self.app.state.session_factory() as db:
            expected = [r.id for r in db.scalars(select(AuditEvent).where(AuditEvent.project_id == self.project_id)
                                                 .order_by(AuditEvent.created_at.desc(), AuditEvent.id))]
        for size in (5, 7, 10):
            rows, pages = self.walk(size)
            self.assertGreater(pages, 2)
            ids = [r["id"] for r in rows]
            self.assertEqual(len(ids), len(set(ids)), f"a row came twice at page size {size}")
            self.assertEqual(ids, expected, f"page size {size}")

    def test_before_alone_still_means_strictly_older(self):
        self.seed(same=6, other=0)
        everything = self.page(limit=200)
        tied = [r for r in everything if r["action"] == "tie"]
        stamp = tied[0]["created_at"]
        self.assertTrue(all(r["created_at"] < stamp for r in self.page(before=stamp, limit=200)))
        self.assertEqual(len(self.page(before=stamp, before_id=tied[2]["id"], limit=200)), len(everything) - everything.index(tied[2]) - 1)

    def test_a_cursor_id_without_a_time_is_refused(self):
        reply = self.client.get(f"/projects/{self.project_id}/audit", headers=self.owner_h, params={"before_id": "x"})
        self.assertEqual(reply.status_code, 422)


class WarmUpTest(HardeningBase):
    def resync(self):
        """A second sync run the way the scheduler does it (no HTTP), after the index has been emptied."""
        rag.invalidate_index(self.repo_id)
        self.assertNotIn(self.repo_id, rag._FEATURE_CACHE)
        return sync_jobs.run_sync(self.app.state.session_factory, self.app.state.settings, self.repo_id, "main",
                                  actor_id=None, trigger="weekly", limit=50,
                                  github_for=lambda db, repo, project: InsightGitHub("token"))

    def test_the_features_of_the_branch_exist_when_the_sync_returns(self):
        self.resync()
        _, store = rag._FEATURE_CACHE[self.repo_id]
        self.assertGreater(len(store), 0)
        self.assertEqual(len(store), self.count(MemoryChunk, MemoryChunk.repository_id == self.repo_id)
                         + self.count(FileChunk, FileChunk.repository_id == self.repo_id))

    def test_the_first_question_after_a_sync_builds_no_features(self):
        self.resync()
        built = []
        original = rag._Feature

        def counting(chunk):
            built.append(chunk.id)
            return original(chunk)

        with patch("app.rag._Feature", counting), Outside():
            self.chat(QUESTION)
        self.assertEqual(built, [])

    def test_the_slot_is_free_while_the_features_are_built(self):
        seen = []
        real = sync_jobs._features
        with patch("app.sync_jobs._features", lambda *a: (seen.append(sync_jobs.is_running(self.repo_id, "main")), real(*a))[1]):
            self.resync()
        self.assertEqual(seen, [False])

    def test_a_failure_while_warming_is_logged_and_the_sync_still_succeeds(self):
        with patch("app.sync_jobs._features", side_effect=RuntimeError("boom")), self.assertLogs("devhive.sync", "WARNING"):
            result = self.resync()
        self.assertEqual(result["coverage"]["indexed_files"], 2)
        status = self.client.get(f"/repositories/{self.repo_id}/sync-status", headers=self.owner_h, params={"branch": "main"}).json()
        self.assertEqual(status["state"], "done")

    def test_a_failed_sync_warms_nothing(self):
        def failing(db, repo, project):
            raise RuntimeError("GitHub is down")

        rag.invalidate_index(self.repo_id)
        with patch("app.sync_jobs._features") as warm, self.assertLogs("devhive.sync", "ERROR"):
            with self.assertRaises(RuntimeError):
                sync_jobs.run_sync(self.app.state.session_factory, self.app.state.settings, self.repo_id, "main",
                                   actor_id=None, trigger="weekly", limit=50, github_for=failing)
        warm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
