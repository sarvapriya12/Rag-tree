"""Declarative microservice topology and strict per-service SQL table ownership."""
from __future__ import annotations

from copy import copy
from dataclasses import dataclass
from sqlalchemy import Column, Index, MetaData, Table

SERVICE_PORTS: dict[str, int] = {
    "gateway": 8000,
    "identity": 8001,
    "indexer": 8002,
    "timeline": 8003,
    "ai_orchestrator": 8004,
}

# Every SQLAlchemy table in DevHive belongs to strictly one owning microservice.
SERVICE_TABLES: dict[str, tuple[str, ...]] = {
    "identity": (
        "users",
        "user_llm_credentials",
        "llm_credentials",
        "github_profiles",
        "external_identities",
        "session_tokens",
        "password_reset_uses",
        "projects",
        "roles",
        "memberships",
        "member_repo_access",
        "branch_overrides",
        "github_invites",
        "invitations",
        "audit_events",
        "workspace_settings",
        "cctb_policies",
    ),
    "indexer": (
        "repositories",
        "read_only_repositories",
        "commit_records",
        "memory_chunks",
        "file_chunks",
        "symbols",
        "file_meta",
        "folder_summaries",
        "repo_guides",
        "file_dependencies",
        "branch_graph_states",
        "branch_snapshots",
        "branch_embedding_states",
        "weekly_sync_runs",
        "branch_sync_status",
    ),
    "timeline": (
        "tcc_records",
        "push_events",
        "cctb_revisions",
        "file_review_notes",
        "question_log",
    ),
    "ai_orchestrator": (
        "llm_usage",
        "answer_cache",
        "explain_runs",
        "explain_parts",
        "explain_run_files",
        "file_explanations",
    ),
}


@dataclass(frozen=True)
class AuthContext:
    """Verified caller identity and workspace authorization snapshot returned by identity-service."""
    user_id: str
    email: str
    name: str
    github_connected: bool
    github_login: str | None = None
    project_id: str | None = None
    project_name: str | None = None
    owner_id: str | None = None
    is_owner: bool = False
    effective_bits: int = 0
    repo_limited: bool = False
    allowed_repo_ids: tuple[str, ...] | None = None


def clone_service_metadata(source: MetaData, service_name: str) -> MetaData:
    """Build an isolated SQLAlchemy MetaData containing only tables owned by `service_name`.

    Cross-service ForeignKey constraints are omitted so each microservice owns an
    independent database without foreign-table SQLite/Postgres coupling.
    """
    allowed = set(SERVICE_TABLES[service_name])
    isolated = MetaData()
    for table_name in SERVICE_TABLES[service_name]:
        src_table = source.tables.get(table_name)
        if src_table is None:
            continue
        columns: list[Column] = []
        for col in src_table.columns:
            cloned = Column(
                col.name,
                col.type,
                primary_key=col.primary_key,
                nullable=col.nullable,
                index=col.index,
                unique=col.unique,
                default=copy(col.default) if col.default is not None else None,
                onupdate=copy(col.onupdate) if col.onupdate is not None else None,
                server_default=col.server_default,
            )
            columns.append(cloned)
        tbl = Table(table_name, isolated, *columns)
        for idx in src_table.indexes:
            col_names = [c.name for c in idx.columns]
            if idx.name and not any(c.index for c in idx.columns):
                Index(idx.name, *[tbl.c[n] for n in col_names], unique=idx.unique)
    return isolated
