"""The background worker for explain runs: it claims a run with a lease, works through its steps one at a time,
and saves every step the moment it finishes, so a restart carries on where the run stopped.

- Claiming. A run is claimed by a compare-and-set on its lease (the pattern of `scheduler.claim_week`), oldest
  first, questions before walkthroughs. Every write checks the lease in the same transaction, so a thread that
  has lost its lease stops without writing.
- Resuming. A lease that ran out with an owner on it means the process died. The next claimant puts the steps
  that were `running` back to `pending` and counts a resume; past MAX_RESUMES the run fails.
- Checks before each step: cancel, rights, workspace policy, daily cap, the branch's commit, the daily request
  quota. A failed check pauses or stops the run with a reason.
- Patience. A step that is rate limited, unavailable or answers with nothing is tried again after 20, 60 and
  120 seconds (give or take 20%). After the last try the step is marked failed and the run goes on; three failed
  steps in a row make the run wait five minutes. Waiting is done in short slices that keep the lease alive and
  watch for a cancel.
- Saving. One short transaction per step. If the database is busy (a sync holds the writer) the paid-for text is
  kept in memory and the commit is tried again after 5, 15 and 30 seconds.

Nothing here logs code, prompts or keys: one line per step with its status, provider, attempts, time and tokens.
"""

import copy
import json
import logging
import random
import time
import uuid
from datetime import timedelta
from threading import Condition, Event, Thread
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from . import answer_cache, explain_runs as engine, retention, usage as usage_meter
from .config import Settings
from .models import ExplainPart, ExplainRun, ExplainRunFile, FileExplanation, Project, Repository, User
from .permissions import Permission, effective_bits, repository_for
from .router import Plan, workspace_policy

logger = logging.getLogger("devhive.explain")

LEASE = timedelta(seconds=60)
HEARTBEAT = 15  # seconds between lease renewals while waiting or inside a model call
SLICE = 1.0  # seconds slept at a time, so a cancel or a stop is noticed quickly
BACKOFF = (20, 60, 120)  # seconds before the 2nd, 3rd and 4th try of a step
MAX_RESUMES = 5
BREAKER_AFTER = 3  # failed steps in a row
BREAKER_WAIT = timedelta(minutes=5)
COMMIT_RETRY = (5, 15, 30)  # seconds before each new try to commit a finished step
IDLE_POLL = 5  # seconds an idle thread waits before looking for work again
RETENTION_EVERY = timedelta(hours=24)
RUNNABLE = ("queued", "planning", "running", "synthesizing")
PAUSE_TEXT = {
    "workspace_off": "Outside AI is switched off for this workspace, and no model on this machine can do this job.",
    "not_configured": "No AI provider is set up any more. Add a key on the Account page, then resume.",
    "budget_reached": "The workspace's daily AI budget is used up. This run continues after midnight UTC.",
    "index_changed": "The code changed since this run began. Restart it on the new commit.",
}


def _sleep(seconds: float) -> None:
    """The one place the worker waits; tests replace it with a fake clock."""
    time.sleep(seconds)


def jitter(seconds: float) -> float:
    return seconds * random.uniform(0.8, 1.2)


class LeaseLost(Exception):
    """Another process holds this run now, or it was deleted: stop without writing."""


class Stop(Exception):
    """The run cannot go on right now; it has been left in the state the reason names."""


class Beating:
    """Renews a run's lease every HEARTBEAT seconds while a model call blocks the worker thread."""

    def __init__(self, worker: "Worker", run_id: str):
        self.worker, self.run_id = worker, run_id
        self.done, self.lost = Event(), False

    def __enter__(self) -> "Beating":
        Thread(target=self._beat, name="devhive-explain-beat", daemon=True).start()
        return self

    def _beat(self) -> None:
        while not self.done.wait(HEARTBEAT):
            try:
                if not self.worker.heartbeat(self.run_id):
                    self.lost = True
                    return
            except Exception:
                logger.exception("Explain heartbeat failed")

    def __exit__(self, *exc) -> None:
        self.done.set()


class Worker:
    """One worker thread's state: who it is and how it claims, checks, runs and saves."""

    def __init__(self, factory: sessionmaker, settings: Settings, owner: str | None = None, stop: Event | None = None,
                 max_steps: int | None = None, release: bool = True):
        self.factory, self.settings = factory, settings
        self.owner = owner or str(uuid.uuid4())
        self.stop = stop or Event()
        self.max_steps, self.release_at_end = max_steps, release
        self.steps = 0
        self.streak = 0

    # --- leases ----------------------------------------------------------------

    def claim(self) -> tuple[str, bool] | None:
        """Take the oldest claimable run, questions first. Returns (run id, whether its last owner died)."""
        at = engine.utcnow()
        free = (ExplainRun.lease_owner.is_(None)) | (ExplainRun.lease_until < at)
        due = (ExplainRun.status.in_(RUNNABLE)
               | ((ExplainRun.status == "waiting") & (ExplainRun.not_before.is_(None) | (ExplainRun.not_before <= at)))
               | ((ExplainRun.status == "paused") & (ExplainRun.status_reason == "budget_reached")
                  & (ExplainRun.not_before <= at)))
        with self.factory() as db:
            rows = db.execute(select(ExplainRun.id, ExplainRun.lease_owner).where(due, free)
                              .order_by(ExplainRun.priority, ExplainRun.created_at).limit(5)).all()
            for run_id, previous in rows:
                changed = db.execute(update(ExplainRun).where(ExplainRun.id == run_id, free).values(
                    lease_owner=self.owner, lease_until=at + LEASE, heartbeat_at=at),
                    # SQLite hands back naive datetimes, so the row cannot be compared in Python.
                    execution_options={"synchronize_session": False})
                db.commit()
                if changed.rowcount == 1:
                    return run_id, previous is not None
        return None

    def heartbeat(self, run_id: str) -> bool:
        """Extend the lease; False when it is no longer ours."""
        at = engine.utcnow()
        with self.factory() as db:
            changed = db.execute(update(ExplainRun).where(ExplainRun.id == run_id, ExplainRun.lease_owner == self.owner)
                                 .values(lease_until=at + LEASE, heartbeat_at=at))
            db.commit()
            return changed.rowcount == 1

    def release(self, run_id: str) -> None:
        with self.factory() as db:
            db.execute(update(ExplainRun).where(ExplainRun.id == run_id, ExplainRun.lease_owner == self.owner)
                       .values(lease_owner=None, lease_until=None))
            db.commit()

    def write(self, run_id: str, change, *, retry: bool = False):
        """Run `change(db, run, rev)` in one transaction that first proves the lease is ours. With `retry`, a busy
        database is waited out (the caller keeps the data in memory meanwhile). Raises LeaseLost."""
        delays = (0, *COMMIT_RETRY) if retry else (0,)
        for attempt, delay in enumerate(delays):
            if delay and self.nap(run_id, delay, watch_cancel=False) != "done":
                raise LeaseLost()
            try:
                at = engine.utcnow()
                with self.factory() as db:
                    held = db.execute(update(ExplainRun).where(ExplainRun.id == run_id, ExplainRun.lease_owner == self.owner)
                                      .values(lease_until=at + LEASE, heartbeat_at=at))
                    if held.rowcount != 1:
                        db.rollback()
                        raise LeaseLost()
                    run = db.get(ExplainRun, run_id)
                    run.rev += 1
                    run.updated_at = at
                    result = change(db, run, run.rev)
                    db.commit()
                    return result
            except OperationalError:
                logger.warning("Explain run %s: database busy, commit %d of %d not saved", run_id, attempt + 1, len(delays))
                if attempt == len(delays) - 1:
                    raise
        return None

    def nap(self, run_id: str, seconds: float, watch_cancel: bool = True) -> str:
        """Sleep in slices, keeping the lease alive. Returns done, cancel, lost or stop."""
        waited = since_beat = 0.0
        while waited < seconds:
            if self.stop.is_set():
                return "stop"
            piece = min(SLICE, seconds - waited)
            _sleep(piece)
            waited += piece
            since_beat += piece
            if since_beat >= HEARTBEAT:
                since_beat = 0.0
                if not self.heartbeat(run_id):
                    return "lost"
            if watch_cancel:
                state = self.cancel_state(run_id)
                if state != "ok":
                    return state
        return "done"

    def cancel_state(self, run_id: str) -> str:
        with self.factory() as db:
            row = db.execute(select(ExplainRun.cancel_requested, ExplainRun.lease_owner).where(ExplainRun.id == run_id)).first()
        if row is None or row[1] != self.owner:
            return "lost"
        return "cancel" if row[0] else "ok"

    # --- one run ---------------------------------------------------------------

    def budget_spent(self) -> bool:
        return self.max_steps is not None and self.steps >= self.max_steps

    def work(self, run_id: str, stale: bool) -> None:
        """Work on a claimed run until it finishes, has to wait, or this worker must stop."""
        self.streak = 0
        try:
            if not self.begin(run_id, stale):
                return
            while True:
                if self.stop.is_set() or self.budget_spent():
                    if self.release_at_end:
                        self.release(run_id)  # a worker that stops cleanly lets go at once; a dead one cannot
                    return
                self.heartbeat_or_lose(run_id)
                with self.factory() as db:
                    run = db.get(ExplainRun, run_id)
                    if run is None:
                        raise LeaseLost()
                    cancel, status, priority = run.cancel_requested, run.status, run.priority
                if cancel:
                    self.write(run_id, self.cancelled)
                    return
                if status == "planning":
                    self.plan_run(run_id)
                    continue
                self.preflight(run_id)
                if not self.step(run_id):
                    return
                if priority > 0 and self.question_waiting():
                    self.release(run_id)  # a question is waiting: let a free thread (or this one, next) take it first
                    return
        except LeaseLost:
            logger.info("Explain run %s: lease lost, stopping without writing", run_id)
        except Stop:
            pass
        except Exception:
            logger.exception("Explain run %s stopped unexpectedly", run_id)
            try:
                self.release(run_id)
            except Exception:
                logger.exception("Explain run %s could not give its lease back", run_id)

    def heartbeat_or_lose(self, run_id: str) -> None:
        if not self.heartbeat(run_id):
            raise LeaseLost()

    def question_waiting(self) -> bool:
        at = engine.utcnow()
        with self.factory() as db:
            return db.execute(select(ExplainRun.id).where(
                ExplainRun.priority == 0, ExplainRun.status.in_(RUNNABLE),
                (ExplainRun.lease_owner.is_(None)) | (ExplainRun.lease_until < at)).limit(1)).first() is not None

    def begin(self, run_id: str, stale: bool) -> bool:
        """Bookkeeping when a run is picked up. Returns False when it was failed for too many restarts."""
        def change(db, run, rev):
            at = engine.utcnow()
            if stale:
                run.resumes += 1
                db.execute(update(ExplainPart).where(ExplainPart.run_id == run.id, ExplainPart.status == "running")
                           .values(status="pending", rev=rev))
                logger.info("Explain run %s resumed (%d)", run.id, run.resumes)
                if run.resumes > MAX_RESUMES:
                    self.close(run, "failed", "interrupted", at, "The server restarted too many times while this run worked.")
                    return False
            if run.started_at is None:
                run.started_at = at
            if run.status in ("waiting", "paused"):
                run.status = "running"
                run.wait_reason = run.not_before = run.status_reason = None
            return True
        return bool(self.write(run_id, change))

    @staticmethod
    def close(run: ExplainRun, status: str, reason: str | None, at, error: str | None = None) -> None:
        run.status, run.status_reason, run.error = status, reason, error
        run.wait_reason, run.not_before = None, None
        run.finished_at = at
        run.lease_owner = run.lease_until = None

    @staticmethod
    def cancelled(db, run, rev) -> None:
        Worker.close(run, "cancelled", None, engine.utcnow())
        run.cancel_requested = False

    # --- planning ---------------------------------------------------------------

    def plan_run(self, run_id: str) -> None:
        """Plan a run again (after "restart on the new commit"): files and steps are chosen on the current index."""
        with self.factory() as db:
            run = db.get(ExplainRun, run_id)
            user = db.get(User, run.user_id)
            repo = db.get(Repository, run.repository_id)
            project = db.get(Project, run.project_id)
            if user is None or repo is None or project is None:
                self.write(run_id, lambda d, r, rev: self.close(r, "failed", "access_revoked", engine.utcnow(),
                                                                "The workspace or the person is gone."))
                raise Stop()
            plan = engine.build_plan(db, self.settings, user, repo, project, branch=run.branch,
                                     scope=json.loads(run.scope_json or "[]"), mode=run.mode, question=run.question,
                                     max_files=run.max_files, hint=(run.mode == "question"))
        blocked = plan.estimate.get("blocked")
        if blocked and blocked["reason"] in ("daily_quota", "budget_reached"):
            self.hold(run_id, "waiting" if blocked["reason"] == "daily_quota" else "paused", blocked["reason"], blocked["message"],
                      engine.midnight_after(engine.utcnow()))
            raise Stop()
        if blocked:
            self.write(run_id, lambda d, r, rev: self.close(r, "failed", "error", engine.utcnow(), blocked["message"][:300]))
            raise Stop()

        def change(db, run, rev):
            engine.save_plan(db, run, plan)
            run.status = "queued"

        self.write(run_id, change)

    # --- checks before a step ------------------------------------------------------

    def hold(self, run_id: str, status: str, reason: str, text: str, until=None) -> None:
        """Put a run in `waiting` or `paused` and let go of it."""
        def change(db, run, rev):
            run.status, run.status_reason, run.wait_reason, run.not_before = status, reason, text[:300], until
            run.lease_owner = run.lease_until = None
        self.write(run_id, change)
        logger.info("Explain run %s %s: %s", run_id, status, reason)

    def preflight(self, run_id: str) -> None:
        """The checks before every step. Raises Stop after leaving the run paused, waiting or failed."""
        at = engine.utcnow()
        with self.factory() as db:
            run = db.get(ExplainRun, run_id)
            user = db.get(User, run.user_id)
            verdict = None
            try:
                repo, project = repository_for(db, run.repository_id, user) if user is not None else (None, None)
            except HTTPException:
                repo = project = None
            need = int(Permission.VIEW_REPOSITORY | Permission.VIEW_MEMORY)
            if repo is None or effective_bits(db, project, user, run.branch) & need != need:
                verdict = ("fail", "access_revoked", "You no longer have access to this repository.", None)
            else:
                allowed = workspace_policy(db, project.id)[0]
                plan = Plan(db, self.settings, user, remote=allowed)
                if not plan.routes("map"):
                    reason = "workspace_off" if not allowed and Plan(db, self.settings, user).routes("map") else "not_configured"
                    verdict = ("paused", reason, PAUSE_TEXT[reason], None)
                elif usage_meter.over_cap(db, self.settings, project.id):
                    verdict = ("paused", "budget_reached", PAUSE_TEXT["budget_reached"], engine.midnight_after(at))
                elif answer_cache.head_sha(db, run.repository_id, run.branch) != run.head_sha:
                    verdict = ("paused", "index_changed", PAUSE_TEXT["index_changed"], None)
                else:
                    left = plan.day_quota_left("map")
                    if left is not None and left <= 0:
                        verdict = ("waiting", "daily_quota", "The AI provider's daily request limit is reached. "
                                   "This run continues after midnight UTC.", engine.midnight_after(at))
        if verdict is None:
            return
        status, reason, text, until = verdict
        if status == "fail":
            self.write(run_id, lambda d, r, rev: self.close(r, "failed", reason, engine.utcnow(), text))
        else:
            self.hold(run_id, status, reason, text, until)
        raise Stop()

    # --- one step ------------------------------------------------------------------

    def step(self, run_id: str) -> bool:
        """Do the next piece of work. Returns False when the run is over or left waiting."""
        with self.factory() as db:
            run = db.get(ExplainRun, run_id)
            row = db.execute(select(ExplainPart).where(ExplainPart.run_id == run_id, ExplainPart.status.in_(("pending", "running")))
                             .order_by(ExplainPart.seq).limit(1)).scalar_one_or_none()
            spec = engine.spec_of(row) if row is not None else None
            if spec is None:
                user, project = db.get(User, run.user_id), db.get(Project, run.project_id)
                router_plan = engine.router_plan_for(db, self.settings, user, project)
        if spec is None:
            return self.synthesise(run_id, router_plan)
        outcome = self.execute(run_id, spec)
        if outcome == "stop":
            return False
        if outcome == "failed":
            self.streak += 1
            if self.streak >= BREAKER_AFTER:
                until = engine.utcnow() + BREAKER_WAIT
                self.hold(run_id, "waiting", "rate_limited", f"Several steps in a row failed. Trying again at "
                          f"{until:%H:%M} UTC.", until)
                return False
        else:
            self.streak = 0
        self.steps += 1
        return True

    def synthesise(self, run_id: str, router_plan: Plan) -> bool:
        """No step is open: plan the next folding level, or write the answer."""
        def change(db, run, rev):
            result = engine.advance_synthesis(db, run, self.settings, router_plan)
            if result == "added":
                run.status = "synthesizing"
                engine.refresh_counters(db, run)
            elif result == "finalize":
                engine.finalize_run(db, run)
                logger.info("Explain run %s finished: status=%s answer=%s files=%d/%d calls=%d tokens=%d", run.id, run.status,
                            run.answer_status, run.files_done + run.files_reused, run.files_total, run.calls, run.tokens)
            return result
        return self.write(run_id, change) == "added"

    def execute(self, run_id: str, spec: engine.PartSpec) -> str:
        """Run one step to its end, with the patience described in the module note. Returns done, failed, again or stop."""
        attempts_allowed = self.settings.explain_part_attempts
        headroom, effort = 1.0, None
        with self.factory() as db:
            run = db.get(ExplainRun, run_id)
            user, project = db.get(User, run.user_id), db.get(Project, run.project_id)
            ctx = engine.load_context(db, run)
            router_plan = engine.router_plan_for(db, self.settings, user, project)
            reader = engine.FileReader(db, run.repository_id, run.branch)
            inputs = engine.fold_inputs(db, run_id, spec.items) if spec.kind == "reduce" else []
            carry = self.carry_for(db, run_id, spec) if spec.kind == "segment" else ""
            broken = spec.kind == "segment" and self.earlier_segment_failed(db, run_id, spec)
            # Read here, while the session is open: the reader fetches a file's chunks on first use.
            for item in spec.items:
                if item.get("path") and spec.kind != "reduce":
                    reader.lines(item["path"])
                    reader.meta(item["path"])
            reader.links()
            reader.db = None  # everything a step reads is loaded: nothing may touch the database during the model call
            first_route = router_plan.routes("reduce" if spec.kind == "reduce" else "map")
            label = first_route[0].provider.label if first_route else "the AI provider"
        if broken:
            self.fail_part(run_id, spec, "earlier_part", engine.PartOutcome("unavailable"), inputs)
            return "failed"
        attempt = spec.attempts
        while True:
            attempt += 1
            self.write(run_id, lambda d, r, rev: self.mark_running(d, r, rev, spec, attempt))
            with Beating(self, run_id) as beat:
                outcome = self.attempt(router_plan, ctx, reader, spec, carry, inputs, headroom, effort)
            if beat.lost:
                raise LeaseLost()
            if outcome.status == "ok":
                self.write(run_id, lambda d, r, rev: self.save_ok(d, r, rev, spec, outcome, attempt), retry=True)
                self.log_step(run_id, spec, outcome, attempt)
                return "done"
            self.log_step(run_id, spec, outcome, attempt)
            if outcome.status == "not_configured":
                self.write(run_id, lambda d, r, rev: self.requeue(d, r, rev, spec, outcome))
                return "again"
            if outcome.status == "unsafe" or attempt >= attempts_allowed:
                self.fail_part(run_id, spec, outcome.status, outcome, inputs)
                return "failed"
            if outcome.empty:  # the reply was cut by hidden reasoning: more room (capped so retries stay within TPM)
                headroom, effort = min(headroom * 2, 4.0), "low"

            wait = round(jitter(BACKOFF[min(attempt - 1, len(BACKOFF) - 1)]))
            self.write(run_id, lambda d, r, rev: self.mark_waiting(d, r, rev, spec, outcome, wait, attempt, attempts_allowed, label))
            state = self.nap(run_id, wait)
            if state == "cancel":
                self.write(run_id, self.cancelled)
                return "stop"
            if state in ("lost", "stop"):
                if state == "stop" and self.release_at_end:
                    self.release(run_id)
                    return "stop"
                raise LeaseLost() if state == "lost" else Stop()

    def attempt(self, router_plan: Plan, ctx: engine.RunContext, reader: engine.FileReader, spec: engine.PartSpec,
                carry: str, inputs: list[dict], headroom: float, effort: str | None) -> engine.PartOutcome:
        """One try at the step, with a fresh usage count so each try is accounted for on its own."""
        plan = copy.copy(router_plan)
        plan.usage, plan.last_provider, plan.last_empty = {}, None, False
        try:
            if spec.kind == "reduce":
                routes = plan.routes("reduce")
                preferred = effort or engine.synthesis_effort(routes[0].provider.name if routes else "groq")
                return engine.run_fold_part(plan, ctx, spec, inputs, effort=preferred, headroom=headroom)
            return engine.run_files_part(plan, ctx, reader, spec, carry, headroom=headroom, effort=effort or "low")
        except Exception:
            logger.exception("Explain step %s failed unexpectedly", spec.seq)
            return engine.PartOutcome("unavailable")

    @staticmethod
    def carry_for(db, run_id: str, spec: engine.PartSpec) -> str:
        """For a later part of a big file: the note the earlier part wrote."""
        path = spec.items[0]["path"]
        for row in db.execute(select(ExplainPart).where(ExplainPart.run_id == run_id, ExplainPart.kind == "segment",
                                                        ExplainPart.status == "done").order_by(ExplainPart.seq.desc())).scalars():
            if json.loads(row.items_json)[0]["path"] == path and row.segment_index == spec.segment_index - 1:
                return row.text
        return ""

    @staticmethod
    def earlier_segment_failed(db, run_id: str, spec: engine.PartSpec) -> bool:
        if not spec.segment_index:
            return False
        path = spec.items[0]["path"]
        return any(json.loads(row.items_json)[0]["path"] == path for row in db.execute(select(ExplainPart).where(
            ExplainPart.run_id == run_id, ExplainPart.kind == "segment", ExplainPart.status == "failed")).scalars())

    # --- writing a step's state ------------------------------------------------------

    @staticmethod
    def mark_running(db, run, rev, spec: engine.PartSpec, attempt: int) -> None:
        part = db.get(ExplainPart, spec.id)
        part.status, part.attempts, part.next_attempt_at, part.rev = "running", attempt, None, rev
        run.status = "synthesizing" if spec.kind == "reduce" else "running"
        run.status_reason = run.wait_reason = run.not_before = None

    @staticmethod
    def requeue(db, run, rev, spec: engine.PartSpec, outcome: engine.PartOutcome) -> None:
        part = db.get(ExplainPart, spec.id)
        part.status, part.rev = "pending", rev
        usage_meter.record(db, run.project_id, outcome.usage)

    @staticmethod
    def mark_waiting(db, run, rev, spec: engine.PartSpec, outcome: engine.PartOutcome, wait: int, attempt: int,
                     allowed: int, label: str) -> None:
        part = db.get(ExplainPart, spec.id)
        at = engine.utcnow() + timedelta(seconds=wait)
        part.status, part.error, part.next_attempt_at, part.rev = "pending", outcome.status, at, rev
        why = {"rate_limited": f"Waiting for {label}'s per-minute limit", "empty": f"{label} answered with nothing; trying again with more room",
               }.get(outcome.status, f"{label} did not answer")
        run.status, run.status_reason = "waiting", "rate_limited" if outcome.status == "rate_limited" else None
        run.wait_reason = f"{why}, retry in {wait} s, attempt {attempt + 1} of {allowed}"
        run.not_before = at
        usage_meter.record(db, run.project_id, outcome.usage)
        run.tokens += outcome.tokens
        run.calls += sum(int(v.get("calls", 0)) for v in outcome.usage.values())

    @staticmethod
    def save_ok(db, run, rev, spec: engine.PartSpec, outcome: engine.PartOutcome, attempt: int) -> None:
        """Everything one finished step changes, in the transaction the caller opened."""
        part = db.get(ExplainPart, spec.id)
        part.status, part.attempts, part.error, part.next_attempt_at = "done", attempt, None, None
        part.provider, part.tokens, part.ms, part.rev = outcome.provider, outcome.tokens, outcome.ms, rev
        if spec.kind == "reduce":
            part.text = outcome.text
        else:
            last = spec.kind == "files" or spec.segment_index == spec.segment_count - 1
            for item in spec.items:
                path = item["path"]
                note = outcome.notes.get(path)
                row = db.get(ExplainRunFile, (run.id, path))
                if not last:  # an early part of a big file: its note travels to the next part
                    part.text = note or ""
                    continue
                if note:
                    row.status, row.source, row.text, row.part_id, row.rev = "done", "model", note, part.id, rev
                    if run.mode == "walkthrough":
                        Worker.remember(db, run, row, outcome)
                else:
                    row.status, row.rev, row.part_id = "failed", rev, part.id
        usage_meter.record(db, run.project_id, outcome.usage)
        run.tokens += outcome.tokens
        run.calls += sum(int(v.get("calls", 0)) for v in outcome.usage.values())
        run.provider = outcome.provider or run.provider
        run.status_reason = run.wait_reason = run.not_before = None
        engine.refresh_counters(db, run)

    @staticmethod
    def remember(db, run, row: ExplainRunFile, outcome: engine.PartOutcome) -> None:
        """Keep a walkthrough's note for the next walkthrough of the same file version (without this run's label)."""
        key = (run.repository_id, row.path, row.content_hash, engine.PROMPT_VERSION)
        saved = db.get(FileExplanation, key)
        text = engine.strip_labels(row.text)
        at = engine.utcnow()
        if saved is None:
            db.add(FileExplanation(repository_id=key[0], path=key[1], content_hash=key[2], prompt_version=key[3], text=text,
                                   provider=outcome.provider, tokens=outcome.tokens, created_at=at, last_used_at=at))
        else:
            saved.text, saved.provider, saved.last_used_at = text, outcome.provider, at

    def fail_part(self, run_id: str, spec: engine.PartSpec, error: str, outcome: engine.PartOutcome, inputs: list[dict]) -> None:
        """The step is given up on. Its files are marked failed, a folding step leaves a short stand-in note."""
        def change(db, run, rev):
            part = db.get(ExplainPart, spec.id)
            part.status, part.error, part.next_attempt_at, part.rev = "failed", error[:40], None, rev
            if spec.kind == "reduce":
                part.text = part.text or engine.fallback_note(inputs)
            else:
                for item in spec.items:
                    row = db.get(ExplainRunFile, (run.id, item["path"]))
                    if row is not None and row.status == "pending":
                        row.status, row.rev, row.part_id = "failed", rev, part.id
            usage_meter.record(db, run.project_id, outcome.usage)
            run.tokens += outcome.tokens
            run.calls += sum(int(v.get("calls", 0)) for v in outcome.usage.values())
            run.status_reason = run.wait_reason = run.not_before = None
            engine.refresh_counters(db, run)
        self.write(run_id, change, retry=True)
        logger.info("Explain run %s step %d (%s) failed: %s", run_id, spec.seq, spec.kind, error)

    @staticmethod
    def log_step(run_id: str, spec: engine.PartSpec, outcome: engine.PartOutcome, attempt: int) -> None:
        logger.info("step run=%s seq=%d kind=%s status=%s provider=%s attempts=%d ms=%d tokens=%d", run_id, spec.seq, spec.kind,
                    outcome.status, outcome.provider, attempt, outcome.ms, outcome.tokens)

    # --- driving it --------------------------------------------------------------------

    def run_pending(self, max_claims: int = 50) -> int:
        """Claim and work on runs until none is ready, or `max_steps` steps are done. Returns the steps done.

        The tests drive the worker with this instead of a thread. With `release=False` a worker that reaches its
        step limit leaves its lease as it is, which is what a process that died would do."""
        for _ in range(max_claims):
            if self.budget_spent():
                break
            claimed = self.claim()
            if claimed is None:
                break
            self.work(*claimed)
        return self.steps


def run_pending(factory: sessionmaker, settings: Settings, owner: str | None = None, max_steps: int | None = None,
                release: bool = True) -> int:
    return Worker(factory, settings, owner, max_steps=max_steps, release=release).run_pending()


# --- Threads ------------------------------------------------------------------------

class WorkerPool:
    """`settings.explain_threads` daemon threads that claim and run explain runs, stopped by the app's stop event."""

    def __init__(self, factory: sessionmaker, settings: Settings, stop: Event):
        self.factory, self.settings, self.stop = factory, settings, stop
        self.threads: list[Thread] = []
        self.signal = Condition()
        self.generation = 0

    def start(self) -> None:
        for index in range(self.settings.explain_threads):
            thread = Thread(target=self._main, args=(index,), name=f"devhive-explain-{index}", daemon=True)
            thread.start()
            self.threads.append(thread)

    def alive(self) -> int:
        return sum(1 for thread in self.threads if thread.is_alive())

    def ensure(self) -> None:
        """Start any thread that has died, and wake the idle ones: a run was just made or looked at."""
        if not self.stop.is_set():
            for index, thread in enumerate(self.threads):
                if not thread.is_alive():
                    self.threads[index] = replacement = Thread(target=self._main, args=(index,),
                                                               name=f"devhive-explain-{index}", daemon=True)
                    replacement.start()
        self.wake()

    def wake(self) -> None:
        with self.signal:
            self.generation += 1
            self.signal.notify_all()

    def join(self, timeout: float = 2) -> None:
        self.wake()
        for thread in self.threads:
            thread.join(timeout=timeout)

    def _main(self, index: int) -> None:
        worker = Worker(self.factory, self.settings, stop=self.stop)
        last_purge = None
        seen = self.generation
        while not self.stop.is_set():
            try:
                at = engine.utcnow()
                if index == 0 and (last_purge is None or at - last_purge >= RETENTION_EVERY):
                    last_purge = at  # noted first: a purge that fails is tried again tomorrow, not every few seconds
                    try:
                        retention.purge(self.factory, at)
                    except Exception:
                        logger.exception("Retention purge failed")
                claimed = worker.claim()
                if claimed is not None:
                    worker.work(*claimed)
                    seen = self.generation
                    continue
            except Exception:
                logger.exception("Explain worker loop failed")
            with self.signal:
                if self.generation == seen and not self.stop.is_set():
                    self.signal.wait(IDLE_POLL)
                seen = self.generation


def ensure_running(app) -> None:
    """Called when a run is looked at: after a reload the threads may be gone. A no-op when the worker is off."""
    pool = getattr(app.state, "explain_pool", None)
    if pool is not None:
        pool.ensure()


def wake(app) -> None:
    pool = getattr(app.state, "explain_pool", None)
    if pool is not None:
        pool.wake()
