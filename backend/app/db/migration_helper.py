from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import URL

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

# Exact v0.1.0 baseline schema fingerprint:
# table -> tuple of (name, type_upper, notnull_int, pk_int)
EXPECTED_V010_TABLES: dict[str, tuple[tuple[str, str, int, int], ...]] = {
    "datasets": (
        ("id", "VARCHAR(36)", 1, 1),
        ("filename", "VARCHAR(255)", 1, 0),
        ("row_count", "INTEGER", 1, 0),
        ("column_count", "INTEGER", 1, 0),
        ("uploaded_at", "VARCHAR(40)", 1, 0),
    ),
    "conversations": (
        ("id", "VARCHAR(36)", 1, 1),
        ("dataset_id", "VARCHAR(36)", 1, 0),
        ("title", "VARCHAR(120)", 1, 0),
        ("created_at", "VARCHAR(40)", 1, 0),
        ("updated_at", "VARCHAR(40)", 1, 0),
    ),
    "conversation_messages": (
        ("id", "INTEGER", 1, 1),
        ("conversation_id", "VARCHAR(36)", 1, 0),
        ("role", "VARCHAR(20)", 1, 0),
        ("content", "TEXT", 1, 0),
        ("model", "VARCHAR(120)", 0, 0),
        ("plan_json", "TEXT", 0, 0),
        ("analysis_json", "TEXT", 0, 0),
        ("created_at", "VARCHAR(40)", 1, 0),
    ),
    "saved_analyses": (
        ("id", "VARCHAR(36)", 1, 1),
        ("dataset_id", "VARCHAR(36)", 1, 0),
        ("name", "VARCHAR(120)", 1, 0),
        ("plan_json", "TEXT", 1, 0),
        ("created_at", "VARCHAR(40)", 1, 0),
        ("updated_at", "VARCHAR(40)", 1, 0),
    ),
}

# index_name -> (table_name, unique_flag, tuple_of_columns)
EXPECTED_V010_INDEXES: dict[str, tuple[str, int, tuple[str, ...]]] = {
    "ix_conversation_messages_conversation_id": (
        "conversation_messages",
        0,
        ("conversation_id",),
    ),
    "ix_conversations_dataset_id": (
        "conversations",
        0,
        ("dataset_id",),
    ),
    "ix_saved_analyses_dataset_id": (
        "saved_analyses",
        0,
        ("dataset_id",),
    ),
}

# table_name -> frozenset of (from_col, target_table, to_col)
EXPECTED_V010_FOREIGN_KEYS: dict[str, frozenset[tuple[str, str, str]]] = {
    "datasets": frozenset(),
    "conversations": frozenset(),
    "conversation_messages": frozenset({
        ("conversation_id", "conversations", "id"),
    }),
    "saved_analyses": frozenset(),
}


@dataclass(frozen=True)
class SchemaCheckResult:
    ok: bool
    differences: list[str] = field(default_factory=list)


class IncompatibleSchemaError(RuntimeError):
    """Raised when an existing SQLite DB does not match v0.1.0 baseline."""


def backup_sqlite_db(db_path: Path, backup_dir: Path | None = None) -> Path:
    """Create a WAL-safe backup copy using SQLite's online backup API."""
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target_dir = db_path.parent if backup_dir is None else backup_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    backup_path = target_dir / f"{db_path.name}.pre-v0.2.0-{timestamp}.bak"

    if backup_path.exists():
        raise FileExistsError(f"Refusing to overwrite backup: {backup_path}")

    with (
        sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as src,
        sqlite3.connect(backup_path) as dst,
    ):
        src.backup(dst)

    return backup_path


def verify_v010_baseline_schema(db_path: Path) -> SchemaCheckResult:
    """Strictly verify that a SQLite DB matches the exact v0.1.0 schema."""
    diffs: list[str] = []

    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        actual_tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }

        expected_table_names = set(EXPECTED_V010_TABLES)
        missing_tables = sorted(expected_table_names - actual_tables)
        extra_tables = sorted(actual_tables - expected_table_names)

        if missing_tables:
            diffs.append(f"Missing tables: {missing_tables}")
        if extra_tables:
            diffs.append(f"Unexpected tables: {extra_tables}")

        for table_name in sorted(expected_table_names & actual_tables):
            raw_cols = conn.execute(
                f'PRAGMA table_info("{table_name}")'
            ).fetchall()
            actual_cols = tuple(
                (col[1], (col[2] or "").strip().upper(), col[3], col[5])
                for col in raw_cols
            )
            expected_cols = EXPECTED_V010_TABLES[table_name]
            if actual_cols != expected_cols:
                diffs.append(
                    f"Column mismatch on '{table_name}': "
                    f"expected={expected_cols}, actual={actual_cols}"
                )

            raw_fks = conn.execute(
                f'PRAGMA foreign_key_list("{table_name}")'
            ).fetchall()
            actual_fks = frozenset(
                (fk[3], fk[2], fk[4]) for fk in raw_fks
            )
            expected_fks = EXPECTED_V010_FOREIGN_KEYS[table_name]
            if actual_fks != expected_fks:
                diffs.append(
                    f"Foreign-key mismatch on '{table_name}': "
                    f"expected={sorted(expected_fks)}, "
                    f"actual={sorted(actual_fks)}"
                )

        actual_indexes: dict[str, tuple[str, int, tuple[str, ...]]] = {}
        for table_name in sorted(expected_table_names & actual_tables):
            for idx in conn.execute(
                f'PRAGMA index_list("{table_name}")'
            ).fetchall():
                idx_name = idx[1]
                # Skip SQLite autoindexes generated for PK/UNIQUE constraints.
                if idx[3] == "pk" or idx_name.startswith("sqlite_autoindex_"):
                    continue
                idx_cols = tuple(
                    col[2]
                    for col in conn.execute(
                        f'PRAGMA index_info("{idx_name}")'
                    ).fetchall()
                )
                actual_indexes[idx_name] = (table_name, idx[2], idx_cols)

        if actual_indexes != EXPECTED_V010_INDEXES:
            diffs.append(
                f"Index mismatch: expected={EXPECTED_V010_INDEXES}, "
                f"actual={actual_indexes}"
            )

    return SchemaCheckResult(ok=not diffs, differences=diffs)


def build_alembic_config(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["sqlalchemy_url"] = URL.create(
        "sqlite+pysqlite",
        database=str(db_path),
    )
    return cfg


def migrate_database(db_path: Path) -> str:
    """Safely migrate a fresh or verified v0.1.0 SQLite DB to head.

    Returns one of: 'fresh_upgraded', 'v010_stamped_and_upgraded', 'upgraded'.
    Raises IncompatibleSchemaError without stamping if an unversioned DB
    does not match the exact v0.1.0 baseline schema fingerprint.
    """
    cfg = build_alembic_config(db_path)

    if not db_path.exists():
        db_path.parent.mkdir(parents=True, exist_ok=True)
        command.upgrade(cfg, "head")
        return "fresh_upgraded"

    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }

    if not tables:
        command.upgrade(cfg, "head")
        return "fresh_upgraded"

    if "alembic_version" in tables:
        command.upgrade(cfg, "head")
        return "upgraded"

    check = verify_v010_baseline_schema(db_path)
    if not check.ok:
        details = "; ".join(check.differences)
        raise IncompatibleSchemaError(
            f"Refusing to stamp incompatible SQLite schema: {details}"
        )

    command.stamp(cfg, "0001_baseline")
    command.upgrade(cfg, "head")
    return "v010_stamped_and_upgraded"
