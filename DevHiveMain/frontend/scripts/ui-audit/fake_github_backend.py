"""Run the real DevHive backend (:8011 unless --port says otherwise) with GitHub replaced by a stand-in, on a fresh database.

--port and --db (default devhive_e2e_oauth.db in the temp folder) let two builders run their own.

Only the three calls that would leave the machine are replaced: redeeming the OAuth code, reading the GitHub
account, and revoking the grant. Everything else (routes, database, sessions, guards) is the real code.
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

BACKEND = str(Path(__file__).resolve().parents[3] / "backend")  # DevHiveMain/backend
sys.path.insert(0, BACKEND)
options = argparse.ArgumentParser()
options.add_argument("--port", type=int, default=8011)
options.add_argument("--db", default=str(Path(tempfile.gettempdir()) / "devhive_e2e_oauth.db"))
args = options.parse_args()
db = Path(args.db)
for suffix in ("", "-journal"):
    Path(str(db) + suffix).unlink(missing_ok=True)
os.environ.update({
    "DEVHIVE_SECRET": "e2e-secret-at-least-32-characters-long-xx",
    "DEVHIVE_DATABASE_URL": f"sqlite:///{db.as_posix()}",
    "DEVHIVE_WEEKLY_SYNC_ENABLED": "false", "DEVHIVE_WARM_MODEL": "false",
    "DEVHIVE_GITHUB_CLIENT_ID": "fake-client-id", "DEVHIVE_GITHUB_CLIENT_SECRET": "fake-client-secret",
    "SUPABASE_URL": "", "SUPABASE_PUBLISHABLE_KEY": "", "DEVHIVE_GROQ_API_KEY": "",
})

import uvicorn
import app.routes.auth as auth
from app.config import Settings
from app.main import create_app

GRANTS = {  # code -> (token, scopes)
    "code-new-person": ("token-new", {"read:user", "user:email"}),
    "code-repo-new": ("token-new-repo", {"repo", "read:user", "user:email"}),
    "code-existing-repo": ("token-existing-repo", {"repo", "read:user"}),
}
ACCOUNTS = {
    "token-new": {"id": 1001, "login": "newbie", "name": "New Person"},
    "token-new-repo": {"id": 1001, "login": "newbie", "name": "New Person"},
    "token-existing-repo": {"id": 2002, "login": "existing-dev", "name": "Existing"},
}
EMAILS = {"token-new": [{"email": "newbie@example.com", "verified": True, "primary": True}],
          "token-new-repo": [{"email": "newbie@example.com", "verified": True, "primary": True}]}


class FakeGitHub:
    def __init__(self, token):
        self.token = token

    def identity(self):
        return dict(ACCOUNTS[self.token])

    def emails(self):
        return EMAILS.get(self.token, [])

    def my_repositories(self):
        return []


def fake_exchange(client_id, client_secret, code, verifier, redirect_uri):
    assert client_id == "fake-client-id" and client_secret == "fake-client-secret", "wrong app credentials"
    assert len(verifier) >= 43, "PKCE verifier missing"
    token, scopes = GRANTS[code]
    return {"token": token, "scopes": set(scopes)}


auth.exchange_code = fake_exchange
auth.GitHubClient = FakeGitHub
auth.revoke_grant = lambda client_id, secret, token: print(f"REVOKED grant for {token}", flush=True) or True

uvicorn.run(create_app(Settings.from_env()), host="127.0.0.1", port=args.port, log_level="warning")
