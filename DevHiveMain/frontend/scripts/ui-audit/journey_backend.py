"""The real DevHive backend on :8010 with a throwaway database, GitHub replaced by the unit-test stand-ins, no AI keys.

Start it, then run a frontend with BACKEND_URL=http://127.0.0.1:8010 on :3010 (its own NEXT_DIST_DIR and a throwaway
DATABASE_URL, see UI_AUDIT.md) and run: node scripts/ui-audit/journey.mjs
Restart it between runs: it starts from an empty database each time.
Options: --port (default 8010) and --db (default devhive_e2e_b5.db in the temp folder) let two builders run their own.
--seed also creates the account eval@example.com (password "correct horse battery staple"), a workspace "Demo" and
one repository linked by address (https://github.com/other/public) with its default branch synced, so measure.mjs,
theme-check.mjs and a11y.mjs have something to open. It prints "seeded" when that is done.
--fake-ai (opt in) gives the backend a stand-in AI key and answers every model call the way the unit tests do
(app.providers.httpx.post is patched; nothing leaves this machine), so "Explain this code" can be walked end to end:
estimate, start, steps appear, the answer, the download. --fake-delay is the seconds each stand-in call takes (default 1.5), so the
steps can be seen. With --seed as well, the account also gets a finished walkthrough, a walkthrough that is stuck half way
and a Deepest question that is stuck half way (their lease never expires, so no worker touches them), for the screens of
measure.mjs, a11y.mjs and theme-check.mjs. Without --fake-ai nothing about AI changes: no key, so Explain shows its "not set up" message.
"""
import argparse
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from pathlib import Path as _P

BACKEND = str(_P(__file__).resolve().parents[3] / "backend")  # DevHiveMain/backend
sys.path.insert(0, BACKEND)
sys.path.insert(0, BACKEND + "/tests")
options = argparse.ArgumentParser()
options.add_argument("--port", type=int, default=8010)
options.add_argument("--db", default=str(Path(tempfile.gettempdir()) / "devhive_e2e_b5.db"))
options.add_argument("--seed", action="store_true", help="create the eval account, a workspace and a synced repository")
options.add_argument("--fake-ai", action="store_true", help="answer model calls with the unit tests' stand-in (nothing is sent anywhere)")
options.add_argument("--fake-delay", type=float, default=1.5, help="seconds each stand-in model call takes (with --fake-ai)")
args = options.parse_args()
db = Path(args.db)
for suffix in ("", "-journal"):
    Path(str(db) + suffix).unlink(missing_ok=True)
os.environ.update({
    "DEVHIVE_SECRET": "e2e-secret-at-least-32-characters-long-xx",
    "DEVHIVE_DATABASE_URL": f"sqlite:///{db.as_posix()}",
    "DEVHIVE_WEEKLY_SYNC_ENABLED": "false", "DEVHIVE_WARM_MODEL": "false", "DEVHIVE_SUMMARIES": "false",
    "DEVHIVE_EMBEDDING_MODEL": "", "DEVHIVE_RAG_BACKEND": "local",
    "DEVHIVE_GROQ_API_KEY": "", "DEVHIVE_GEMINI_API_KEY": "", "DEVHIVE_GITHUB_TOKEN": "",
    "DEVHIVE_GITHUB_CLIENT_ID": "fake-client-id", "DEVHIVE_GITHUB_CLIENT_SECRET": "fake-client-secret",
    "SUPABASE_URL": "", "SUPABASE_PUBLISHABLE_KEY": "", "SUPABASE_SECRET_KEY": "",
    "DEVHIVE_SITE_URL": "http://127.0.0.1:3010",
})
if args.fake_ai:  # a made-up key (it only has to exist) and generous limits, so the stand-in is never rate limited
    os.environ.update({"DEVHIVE_GROQ_API_KEY": "gsk_stand_in_key_for_the_journey_0123456789", "DEVHIVE_GROQ_TPM": "60000",
                       "DEVHIVE_GROQ_RPM": "600", "DEVHIVE_GROQ_RPD": "100000", "DEVHIVE_EXPLAIN_WORKER": "true"})
else:
    os.environ["DEVHIVE_EXPLAIN_WORKER"] = "false"

import uvicorn
import app.routes.auth as auth
import app.routes.people as people
import app.routes.repositories as repositories
from app.config import Settings
from app.main import create_app
from test_explain_runs import FakeModel
from test_insights import InsightGitHub
from test_people import AuthGitHub, PeopleGitHub, fake_exchange

class JourneyGitHub(InsightGitHub):
    """The unit tests' commits and files, and a branch that contains every commit (the tests' compare says "diverged",
    which makes a commit's detail on the History page answer 404)."""

    def compare(self, owner, name, base, head):
        return {"status": "ahead"}


auth.exchange_code = fake_exchange
auth.GitHubClient = AuthGitHub
repositories.GitHubClient = JourneyGitHub
people.GitHubClient = PeopleGitHub


def seed(application):
    """Go through the app's own routes (an in-process client), so the data is what a person would have made."""
    from fastapi.testclient import TestClient
    client = TestClient(application)
    made = client.post("/auth/register", json={"email": "eval@example.com", "name": "Eve Eval", "password": "correct horse battery staple"})
    assert made.status_code == 201, made.text
    headers = {"Authorization": "Bearer " + made.json()["token"]}
    project = client.post("/projects", json={"name": "Demo"}, headers=headers)
    assert project.status_code == 201, project.text
    repo = client.post(f"/projects/{project.json()['id']}/repositories/from-url", json={"url": "https://github.com/other/public"}, headers=headers)
    assert repo.status_code == 201, repo.text
    synced = client.post(f"/repositories/{repo.json()['id']}/sync", params={"branch": repo.json()["default_branch"]}, headers=headers)
    assert synced.status_code == 200, synced.text
    if args.fake_ai:
        seed_runs(application, client, headers, repo.json()["id"], repo.json()["default_branch"])
    print("seeded", flush=True)


class StandIn(FakeModel):
    """The unit tests' scripted model, slowed down so a person (or the journey) can watch the steps arrive."""
    delay = 0.0

    def post(self, url, **kwargs):
        if self.delay:
            time.sleep(self.delay)
        return super().post(url, **kwargs)


def hold(application, run_id):
    """Leave a run half way for good: its lease never ends, so the worker threads leave it alone and its screen stays still."""
    from sqlalchemy import update
    from app.models import ExplainRun
    with application.state.session_factory() as db:
        db.execute(update(ExplainRun).where(ExplainRun.id == run_id).values(
            status="running", lease_owner="audit-hold", lease_until=datetime.now(timezone.utc) + timedelta(days=3650)))
        db.commit()


def seed_runs(application, client, headers, repo_id, branch):
    """A finished walkthrough, a walkthrough half way and a Deepest question half way, made through the real routes and the
    real worker (with the stand-in model, no delay)."""
    from app import explain_worker
    base = f"/repositories/{repo_id}/explain-runs"
    factory, settings = application.state.session_factory, application.state.settings
    done = client.post(base, json={"branch": branch}, headers=headers)
    assert done.status_code == 202, done.text
    explain_worker.run_pending(factory, settings)
    for body, name in (({"branch": branch, "scope": ["src"], "fresh": True}, "walkthrough"),
                       ({"branch": branch, "question": "How does detectFaces work?"}, "question")):
        made = client.post(base, json=body, headers=headers)
        assert made.status_code == 202, made.text
        explain_worker.run_pending(factory, settings, max_steps=1, release=False)
        hold(application, made.json()["run"]["id"])
        print("held", name, flush=True)


application = create_app(Settings.from_env())
if args.fake_ai:
    model = StandIn()
    patch("app.providers.httpx.post", side_effect=model.post).start()
if args.seed:
    seed(application)
if args.fake_ai:
    model.delay = args.fake_delay
uvicorn.run(application, host="127.0.0.1", port=args.port, log_level="warning")
