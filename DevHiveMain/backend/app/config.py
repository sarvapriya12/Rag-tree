import logging
import os
from dataclasses import dataclass, field
from dotenv import load_dotenv

# Jobs a local model may be asked to do first (DEVHIVE_LOCAL_TASKS lists the ones that are switched on).
LOCAL_TASKS = ("summarize", "rewrite", "map", "reduce", "answer_low", "answer_medium")


@dataclass(frozen=True)
class Settings:
    database_url: str
    secret: str = field(repr=False)
    embedding_model: str = ""
    embedding_dim: int = 0
    embedding_max_tokens: int = 1024
    supabase_url: str = ""
    supabase_publishable_key: str = ""
    supabase_secret_key: str = field(default="", repr=False)
    site_url: str = ""
    weekly_sync_enabled: bool = False
    weekly_sync_hour: int = 2
    groq_api_key: str = field(default="", repr=False)
    groq_model: str = "openai/gpt-oss-120b"
    github_token: str = field(default="", repr=False)
    # The GitHub OAuth App used for sign-in and repository access. The backend redeems the sign-in
    # code itself, so the client secret never reaches the browser, and it revokes the grant on disconnect.
    github_client_id: str = ""
    github_client_secret: str = field(default="", repr=False)
    max_index_files: int = 400
    groq_tpm: int = 7000
    warm_model: bool = False
    # Small, fast Groq model for cheap jobs (intent, rewriting the question). It takes no reasoning options.
    groq_fast_model: str = "llama-3.1-8b-instant"
    groq_rpm: int = 0  # 0 means no limit here; DEVHIVE_GROQ_RPM / _RPD supply real values when running
    groq_rpd: int = 0
    # Gemini is reached through its OpenAI-compatible endpoint. Google does not publish free-tier limits,
    # so these are starting points: set the real figures from AI Studio's rate-limit page.
    gemini_api_key: str = field(default="", repr=False)
    gemini_model: str = "gemini-2.5-flash"
    gemini_fast_model: str = "gemini-2.5-flash-lite"
    gemini_tpm: int = 250000
    gemini_rpm: int = 0
    gemini_rpd: int = 0
    # NVIDIA NIM (OpenAI-compatible endpoint at integrate.api.nvidia.com/v1) for Nemotron models.
    nvidia_api_key: str = field(default="", repr=False)
    nvidia_model: str = "nvidia/nemotron-3-ultra-550b-a55b"
    nvidia_fast_model: str = "nvidia/nemotron-3.5-bolt-e4b"
    nvidia_tpm: int = 40000
    nvidia_rpm: int = 40
    nvidia_rpd: int = 0
    # Tokens one workspace may spend per day across providers; 0 means no cap.
    workspace_daily_tokens: int = 0
    # Optional local cross-encoder that re-scores the best search hits (see rerank.py). Empty = off.
    rerank_model: str = ""
    rerank_top: int = 50
    rerank_max_length: int = 1024
    # Background pass that has a model rewrite the most important file, folder and repository summaries after a
    # sync. Off by default here; DEVHIVE_SUMMARIES supplies "true" when running.
    summaries_enabled: bool = False
    summary_files: int = 40
    log_level: str = "INFO"
    # Optional local model served by Ollama. It is used only for the jobs named in local_tasks.
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    ollama_fast_model: str = ""
    ollama_ctx: int = 8192
    ollama_timeout: int = 180
    ollama_allow_remote: bool = False
    local_tasks: tuple[str, ...] = ()
    # Small trained classifier that double-checks no-AI answers: off, shadow (log only) or on.
    intent_model: str = "off"
    intent_threshold: float = 0.8
    # off, or symbols: add likely identifiers from the branch's own symbols to the search.
    query_expansion: str = "off"
    # Background runs that explain code file by file (explain_worker.py). Off in the dataclass so tests and tools
    # that build Settings by hand start no thread; DEVHIVE_EXPLAIN_WORKER supplies "true" when running.
    explain_worker: bool = False
    explain_threads: int = 2
    explain_max_files: int = 300       # a walkthrough reads at most this many files
    explain_question_files: int = 40   # a question run reads this many related files unless asked for more (max 150)
    explain_part_attempts: int = 4     # tries per step before it is marked failed

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        secret = os.getenv("DEVHIVE_SECRET", "")
        if len(secret) < 32:
            raise RuntimeError("DEVHIVE_SECRET must be at least 32 characters")
        backend = os.getenv("DEVHIVE_RAG_BACKEND", "local").strip() or "local"
        if backend != "local":
            logging.getLogger("devhive").warning(
                "DEVHIVE_RAG_BACKEND=%s is no longer used; DevHive always searches its own index", backend)
        log_level = os.getenv("DEVHIVE_LOG_LEVEL", "INFO").strip().upper() or "INFO"
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise RuntimeError("DEVHIVE_LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR")
        local_tasks = tuple(t for t in (p.strip().lower() for p in os.getenv("DEVHIVE_LOCAL_TASKS", "").split(",")) if t)
        if any(t not in LOCAL_TASKS for t in local_tasks):
            raise RuntimeError("DEVHIVE_LOCAL_TASKS may list only: " + ", ".join(LOCAL_TASKS))
        intent_model = os.getenv("DEVHIVE_INTENT_MODEL", "off").strip().lower() or "off"
        if intent_model not in {"off", "shadow", "on"}:
            raise RuntimeError("DEVHIVE_INTENT_MODEL must be off, shadow or on")
        query_expansion = os.getenv("DEVHIVE_QUERY_EXPANSION", "off").strip().lower() or "off"
        if query_expansion not in {"off", "symbols"}:
            raise RuntimeError("DEVHIVE_QUERY_EXPANSION must be off or symbols")
        try:
            intent_threshold = max(0.5, min(float(os.getenv("DEVHIVE_INTENT_THRESHOLD", "0.8")), 0.99))
        except ValueError as exc:
            raise RuntimeError("DEVHIVE_INTENT_THRESHOLD must be a number") from exc
        try:
            sync_hour = int(os.getenv("DEVHIVE_WEEKLY_SYNC_HOUR", "2"))
        except ValueError as exc:
            raise RuntimeError("DEVHIVE_WEEKLY_SYNC_HOUR must be 0 to 23") from exc
        if not 0 <= sync_hour <= 23:
            raise RuntimeError("DEVHIVE_WEEKLY_SYNC_HOUR must be 0 to 23")
        try:
            max_files = max(30, min(int(os.getenv("DEVHIVE_MAX_INDEX_FILES", "400")), 2000))
        except ValueError as exc:
            raise RuntimeError("DEVHIVE_MAX_INDEX_FILES must be a number") from exc
        def number(name: str, default: int, minimum: int = 0) -> int:
            try:
                return max(minimum, int(os.getenv(name, str(default))))
            except ValueError as exc:
                raise RuntimeError(f"{name} must be a number") from exc

        groq_tpm = number("DEVHIVE_GROQ_TPM", 7000, 1000)
        return cls(
            database_url=os.getenv("DEVHIVE_DATABASE_URL", "sqlite:///./devhive.db"),
            secret=secret,
            embedding_model=os.getenv("DEVHIVE_EMBEDDING_MODEL", ""),
            embedding_dim=number("DEVHIVE_EMBEDDING_DIM", 0, 0),
            embedding_max_tokens=min(8192, number("DEVHIVE_EMBEDDING_MAX_TOKENS", 1024, 128)),
            supabase_url=os.getenv("SUPABASE_URL", "").rstrip("/"),
            supabase_publishable_key=os.getenv("SUPABASE_PUBLISHABLE_KEY", ""),
            supabase_secret_key=os.getenv("SUPABASE_SECRET_KEY", ""),
            site_url=os.getenv("DEVHIVE_SITE_URL", "").rstrip("/"),
            weekly_sync_enabled=os.getenv("DEVHIVE_WEEKLY_SYNC_ENABLED", "true").lower() not in {"0", "false", "no"},
            weekly_sync_hour=sync_hour,
            groq_api_key=os.getenv("DEVHIVE_GROQ_API_KEY", "").strip(),
            groq_model=os.getenv("DEVHIVE_GROQ_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b",
            github_token=os.getenv("DEVHIVE_GITHUB_TOKEN", "").strip(),
            github_client_id=os.getenv("DEVHIVE_GITHUB_CLIENT_ID", "").strip(),
            github_client_secret=os.getenv("DEVHIVE_GITHUB_CLIENT_SECRET", "").strip(),
            max_index_files=max_files,
            groq_tpm=groq_tpm,
            warm_model=os.getenv("DEVHIVE_WARM_MODEL", "true").lower() not in {"0", "false", "no"},
            groq_fast_model=os.getenv("DEVHIVE_GROQ_FAST_MODEL", "llama-3.1-8b-instant").strip() or "llama-3.1-8b-instant",
            groq_rpm=number("DEVHIVE_GROQ_RPM", 30),
            groq_rpd=number("DEVHIVE_GROQ_RPD", 1000),
            gemini_api_key=os.getenv("DEVHIVE_GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("DEVHIVE_GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
            gemini_fast_model=os.getenv("DEVHIVE_GEMINI_FAST_MODEL", "gemini-2.5-flash-lite").strip() or "gemini-2.5-flash-lite",
            gemini_tpm=number("DEVHIVE_GEMINI_TPM", 250000, 1000),
            gemini_rpm=number("DEVHIVE_GEMINI_RPM", 10),
            gemini_rpd=number("DEVHIVE_GEMINI_RPD", 250),
            nvidia_api_key=os.getenv("DEVHIVE_NVIDIA_API_KEY", "").strip(),
            nvidia_model=os.getenv("DEVHIVE_NVIDIA_MODEL", "nvidia/nemotron-3-ultra-550b-a55b").strip()
            or "nvidia/nemotron-3-ultra-550b-a55b",
            nvidia_fast_model=os.getenv("DEVHIVE_NVIDIA_FAST_MODEL", "nvidia/nemotron-3.5-bolt-e4b").strip()
            or "nvidia/nemotron-3.5-bolt-e4b",
            nvidia_tpm=number("DEVHIVE_NVIDIA_TPM", 40000, 1000),
            nvidia_rpm=number("DEVHIVE_NVIDIA_RPM", 40),
            nvidia_rpd=number("DEVHIVE_NVIDIA_RPD", 0),
            workspace_daily_tokens=number("DEVHIVE_WORKSPACE_DAILY_TOKENS", 0),
            rerank_model=os.getenv("DEVHIVE_RERANK_MODEL", "").strip(),
            rerank_top=number("DEVHIVE_RERANK_TOP", 50, 5),
            rerank_max_length=min(8192, number("DEVHIVE_RERANK_MAX_LENGTH", 1024, 256)),
            summaries_enabled=os.getenv("DEVHIVE_SUMMARIES", "true").lower() not in {"0", "false", "no"},
            summary_files=number("DEVHIVE_SUMMARY_FILES", 40),
            log_level=log_level,
            ollama_url=os.getenv("DEVHIVE_OLLAMA_URL", "http://127.0.0.1:11434").strip().rstrip("/") or "http://127.0.0.1:11434",
            ollama_model=os.getenv("DEVHIVE_OLLAMA_MODEL", "").strip(),
            ollama_fast_model=os.getenv("DEVHIVE_OLLAMA_FAST_MODEL", "").strip(),
            ollama_ctx=min(131072, number("DEVHIVE_OLLAMA_CTX", 8192, 2048)),
            ollama_timeout=min(1800, number("DEVHIVE_OLLAMA_TIMEOUT", 180, 5)),
            ollama_allow_remote=os.getenv("DEVHIVE_OLLAMA_ALLOW_REMOTE", "").strip().lower() in {"1", "true", "yes"},
            local_tasks=local_tasks,
            intent_model=intent_model,
            intent_threshold=intent_threshold,
            query_expansion=query_expansion,
            explain_worker=os.getenv("DEVHIVE_EXPLAIN_WORKER", "true").strip().lower() not in {"0", "false", "no"},
            explain_threads=min(4, number("DEVHIVE_EXPLAIN_THREADS", 2, 1)),
            explain_max_files=min(2000, number("DEVHIVE_EXPLAIN_MAX_FILES", 300, 10)),
            explain_question_files=min(150, number("DEVHIVE_EXPLAIN_QUESTION_FILES", 40, 5)),
            explain_part_attempts=min(8, number("DEVHIVE_EXPLAIN_PART_ATTEMPTS", 4, 1)),
        )
