"""Split DevHive monolith SQLite database (`backend/devhive.db`) into per-microservice databases."""
from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEVHIVE_ROOT = ROOT / "DevHiveMain"
sys.path.insert(0, str(DEVHIVE_ROOT / "shared"))
sys.path.insert(0, str(DEVHIVE_ROOT / "backend"))

from devhive_shared.config import SERVICE_DATA_DIR, ensure_backend_on_path  # noqa: E402
from devhive_shared.topology import SERVICE_TABLES, clone_service_metadata  # noqa: E402

ensure_backend_on_path()
from app.database import Base, make_engine  # noqa: E402
import app.models  # noqa: F401, E402


def split_monolith_db(source_db: Path, out_dir: Path | None = None) -> dict[str, dict[str, int]]:
    if not source_db.exists():
        raise FileNotFoundError(f"Monolith DB not found: {source_db}")
    target_dir = out_dir or SERVICE_DATA_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    backup = source_db.with_suffix(".db.bak")
    if not backup.exists():
        shutil.copy2(source_db, backup)

    src_conn = sqlite3.connect(str(source_db))
    src_tables = {
        row[0]
        for row in src_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    report: dict[str, dict[str, int]] = {}

    try:
        for service_name, tables in SERVICE_TABLES.items():
            dest_path = target_dir / f"{service_name}.db"
            if dest_path.exists():
                dest_path.unlink()
            engine = make_engine(f"sqlite:///{dest_path.as_posix()}")
            metadata = clone_service_metadata(Base.metadata, service_name)
            metadata.create_all(engine)
            engine.dispose()

            dest_conn = sqlite3.connect(str(dest_path))
            dest_conn.execute("PRAGMA foreign_keys=OFF")
            counts: dict[str, int] = {}
            for table in tables:
                if table not in src_tables:
                    counts[table] = 0
                    continue
                src_cols = [r[1] for r in src_conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
                dst_cols = [r[1] for r in dest_conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
                common = [c for c in dst_cols if c in src_cols]
                if not common:
                    counts[table] = 0
                    continue
                col_list = ", ".join(f'"{c}"' for c in common)
                placeholders = ", ".join("?" for _ in common)
                rows = src_conn.execute(f'SELECT {col_list} FROM "{table}"').fetchall()
                if rows:
                    dest_conn.executemany(
                        f'INSERT INTO "{table}" ({col_list}) VALUES ({placeholders})',
                        rows,
                    )
                counts[table] = len(rows)
            dest_conn.commit()
            dest_conn.close()
            report[service_name] = counts
    finally:
        src_conn.close()
    return report


if __name__ == "__main__":
    default_src = DEVHIVE_ROOT / "backend" / "devhive.db"
    stats = split_monolith_db(default_src)
    for svc, table_counts in stats.items():
        total = sum(table_counts.values())
        non_empty = {k: v for k, v in table_counts.items() if v}
        print(f"[{svc}] total_rows={total} non_empty={non_empty}")
