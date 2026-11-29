import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SECRET = "testing-secret-at-least-32-characters-long"
os.environ.setdefault("DEVHIVE_SECRET", SECRET)
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.config import Settings
from app.database import make_engine
from app.main import add_missing_columns, create_app

HEALTH_KEYS = {"status", "version", "database", "embedding", "reranker", "local_model", "intent_model",
               "query_expansion", "weekly_sync"}


def from_env(**variables) -> Settings:
    """Settings.from_env with the real .env file ignored."""
    with patch("app.config.load_dotenv", lambda *args, **kwargs: None), \
            patch.dict(os.environ, {"DEVHIVE_SECRET": SECRET, **variables}, clear=False):
        return Settings.from_env()


class SettingsContractTest(unittest.TestCase):
    def test_repr_hides_every_secret(self):
        settings = Settings("sqlite://", "s" * 40, groq_api_key="gsk_" + "x" * 30, gemini_api_key="AIza" + "y" * 35,
                            github_client_secret="z" * 20, supabase_secret_key="w" * 20, github_token="t" * 20)
        text_form = repr(settings)
        for value in ("gsk_" + "x" * 30, "AIza" + "y" * 35, "z" * 20, "w" * 20, "t" * 20, "s" * 40):
            self.assertNotIn(value, text_form)

    def test_local_tasks_are_parsed_and_checked(self):
        self.assertEqual(from_env(DEVHIVE_LOCAL_TASKS=" summarize, Rewrite ,").local_tasks, ("summarize", "rewrite"))
        with self.assertRaises(RuntimeError):
            from_env(DEVHIVE_LOCAL_TASKS="summarise")

    def test_old_rag_backend_values_still_start_with_a_warning(self):
        with self.assertLogs("devhive", level="WARNING") as captured:
            settings = from_env(DEVHIVE_RAG_BACKEND="turbovec")
        self.assertIsInstance(settings, Settings)
        self.assertFalse(hasattr(settings, "rag_backend"))
        self.assertIn("no longer used", captured.output[0])

    def test_bad_values_raise_and_numbers_are_clamped(self):
        with self.assertRaises(RuntimeError):
            from_env(DEVHIVE_INTENT_MODEL="maybe")
        with self.assertRaises(RuntimeError):
            from_env(DEVHIVE_QUERY_EXPANSION="everything")
        with self.assertRaises(RuntimeError):
            from_env(DEVHIVE_LOG_LEVEL="LOUD")
        self.assertEqual(from_env(DEVHIVE_OLLAMA_CTX="999999").ollama_ctx, 131072)
        self.assertEqual(from_env(DEVHIVE_OLLAMA_CTX="10").ollama_ctx, 2048)
        self.assertEqual(from_env(DEVHIVE_OLLAMA_TIMEOUT="1").ollama_timeout, 5)
        self.assertEqual(from_env(DEVHIVE_INTENT_THRESHOLD="0.1").intent_threshold, 0.5)
        self.assertEqual(from_env(DEVHIVE_INTENT_THRESHOLD="7").intent_threshold, 0.99)

    def test_ollama_url_is_trimmed_and_remote_needs_a_clear_yes(self):
        settings = from_env(DEVHIVE_OLLAMA_URL=" http://127.0.0.1:11434/ ", DEVHIVE_OLLAMA_ALLOW_REMOTE="Yes",
                            DEVHIVE_LOG_LEVEL="debug")
        self.assertEqual(settings.ollama_url, "http://127.0.0.1:11434")
        self.assertTrue(settings.ollama_allow_remote)
        self.assertEqual(settings.log_level, "DEBUG")
        self.assertFalse(from_env(DEVHIVE_OLLAMA_ALLOW_REMOTE="maybe").ollama_allow_remote)


class AppContractTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.url = f"sqlite:///{Path(self.folder.name, 'contracts.db').as_posix()}"
        self.app = create_app(Settings(self.url, SECRET))
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.app.state.engine.dispose)

    def test_health_has_the_agreed_shape(self):
        response = TestClient(self.app).get("/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(set(body), HEALTH_KEYS)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["database"], "ok")
        self.assertIs(body["local_model"]["enabled"], False)
        self.assertEqual(set(body["weekly_sync"]), {"enabled", "next_run", "last_week", "completed_at",
                                                    "branches_completed", "branches_failed"})
        self.assertEqual(body["embedding"]["mode"], "lexical")
        self.assertNotIn("http", json.dumps(body))

    def test_new_tables_exist(self):
        tables = set(inspect(self.app.state.engine).get_table_names())
        self.assertTrue({"branch_sync_status", "question_log", "workspace_settings"} <= tables)
        columns = {c["name"] for c in inspect(self.app.state.engine).get_columns("users")}
        self.assertIn("email_verified", columns)


class MigrationContractTest(unittest.TestCase):
    def test_existing_accounts_are_trusted_once(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = make_engine(f"sqlite:///{Path(folder, 'old.db').as_posix()}")
            try:
                with engine.begin() as connection:
                    connection.execute(text("CREATE TABLE users (id VARCHAR(36) PRIMARY KEY, email VARCHAR(320), "
                                            "name VARCHAR(100), password_hash TEXT)"))
                    connection.execute(text("INSERT INTO users (id, email, name, password_hash) "
                                            "VALUES ('u1', 'old@example.com', 'Old', 'x')"))
                add_missing_columns(engine)
                self.assertIn("email_verified", {c["name"] for c in inspect(engine).get_columns("users")})
                with engine.connect() as connection:
                    self.assertEqual(connection.execute(
                        text("SELECT email_verified FROM users WHERE id = 'u1'")).scalar(), 1)
                with engine.begin() as connection:
                    connection.execute(text("INSERT INTO users (id, email, name, password_hash, email_verified) "
                                            "VALUES ('u2', 'new@example.com', 'New', 'x', NULL)"))
                add_missing_columns(engine)
                with engine.connect() as connection:
                    self.assertIsNone(connection.execute(
                        text("SELECT email_verified FROM users WHERE id = 'u2'")).scalar())
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
