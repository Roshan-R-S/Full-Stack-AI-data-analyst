import sqlite3
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import text

from app.core.config import DATABASE_FILE
from app.db.migration_helper import (
    IncompatibleSchemaError,
    backup_sqlite_db,
    build_alembic_config,
    migrate_database,
    verify_v010_baseline_schema,
)
from app.db.session import engine as app_engine

FIXTURE_SQL = Path(__file__).resolve().parents[1] / "fixtures" / "v010_schema.sql"

ALL_STORAGE_STATUSES = (
    "ok",
    "missing_table",
    "missing_csv",
    "unexpected_csv",
    "invalid_table_ref",
    "invalid_storage_state",
)


def _create_v010_db(db_path: Path, *, seed_rows: bool = False) -> None:
    sql = FIXTURE_SQL.read_text(encoding="utf-8")
    with sqlite3.connect(db_path) as conn:
        conn.executescript(sql)
        if seed_rows:
            conn.execute(
                "INSERT INTO datasets (id, filename, row_count, column_count, uploaded_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("ds-1", "sales.csv", 10, 4, "2026-10-17T00:00:00+00:00"),
            )
            conn.execute(
                "INSERT INTO conversations (id, dataset_id, title, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("cv-1", "ds-1", "Sales chat", "2026-10-17T00:00:00+00:00", "2026-10-17T00:00:00+00:00"),
            )
            conn.execute(
                "INSERT INTO conversation_messages "
                "(conversation_id, role, content, model, plan_json, analysis_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("cv-1", "user", "Total revenue?", None, None, None, "2026-10-17T00:00:00+00:00"),
            )
            conn.execute(
                "INSERT INTO saved_analyses (id, dataset_id, name, plan_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("sa-1", "ds-1", "By region", "{}", "2026-10-17T00:00:00+00:00", "2026-10-17T00:00:00+00:00"),
            )
            conn.commit()


def test_app_engine_enables_sqlite_foreign_keys():
    with app_engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1


def test_fresh_database_migrates_to_head_and_enforces_constraints(tmp_path: Path):
    db_path = tmp_path / "fresh.db"
    outcome = migrate_database(db_path)

    assert outcome == "fresh_upgraded"

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert version == "0002_etl_duckdb"

        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert tables == {
            "alembic_version",
            "conversation_messages",
            "conversations",
            "datasets",
            "pending_cleanups",
            "pipeline_runs",
            "pipelines",
            "saved_analyses",
        }

        # Every permitted storage_status (including 21-char invalid_storage_state) succeeds.
        for idx, status in enumerate(ALL_STORAGE_STATUSES):
            conn.execute(
                "INSERT INTO datasets "
                "(id, filename, row_count, column_count, uploaded_at, storage_status) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (f"ds-{idx}", "f.csv", 1, 1, "2026-12-20T00:00:00+00:00", status),
            )

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO datasets "
                "(id, filename, row_count, column_count, uploaded_at, storage_status) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("ds-bad", "f.csv", 1, 1, "2026-12-20T00:00:00+00:00", "bogus_status"),
            )

        # Self-referencing parent_dataset_id FK enforces ON DELETE RESTRICT.
        conn.execute(
            "INSERT INTO datasets "
            "(id, filename, row_count, column_count, uploaded_at, layer, storage_backend, "
            "parent_dataset_id, ingestion_mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("ds-child", "c.csv", 1, 1, "2026-12-20T00:00:00+00:00", "processed", "duckdb", "ds-0", "elt"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM datasets WHERE id = 'ds-0'")

        # Leaves-first deletion works cleanly.
        conn.execute("DELETE FROM datasets WHERE id = 'ds-child'")
        conn.execute("DELETE FROM datasets WHERE id = 'ds-0'")

        # pipeline_runs.pipeline_id uses ON DELETE SET NULL.
        conn.execute(
            "INSERT INTO pipelines (id, name, default_mode, steps_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("p-1", "Clean", "elt", "[]", "2026-12-20T00:00:00+00:00", "2026-12-20T00:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO pipeline_runs "
            "(id, pipeline_id, intended_staging_table, intended_output_table, "
            "mode, status, steps_json, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "r-1",
                "p-1",
                "processed._tmp_00000000000000000000000000000001",
                "processed.ds_00000000000000000000000000000002",
                "elt",
                "pending",
                "[]",
                "2026-12-20T00:00:00+00:00",
            ),
        )
        conn.execute("DELETE FROM pipelines WHERE id = 'p-1'")
        pipeline_id = conn.execute(
            "SELECT pipeline_id FROM pipeline_runs WHERE id = 'r-1'"
        ).fetchone()[0]
        assert pipeline_id is None


def test_sanitized_v010_fixture_stamps_and_upgrades_preserving_data(tmp_path: Path):
    db_path = tmp_path / "v010.db"
    _create_v010_db(db_path, seed_rows=True)

    check = verify_v010_baseline_schema(db_path)
    assert check.ok, check.differences

    outcome = migrate_database(db_path)
    assert outcome == "v010_stamped_and_upgraded"

    # Re-running is idempotent.
    assert migrate_database(db_path) == "upgraded"

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT id, filename, row_count, layer, storage_backend, "
            "storage_status, duckdb_table, parent_dataset_id, ingestion_mode "
            "FROM datasets WHERE id = 'ds-1'"
        ).fetchone()
        assert row == ("ds-1", "sales.csv", 10, "raw", "csv", "ok", None, None, "raw")
        assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM conversation_messages").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM saved_analyses").fetchone()[0] == 1
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

        # Existing storage_status declared type is VARCHAR(24).
        cols = {c[1]: c[2] for c in conn.execute("PRAGMA table_info('datasets')").fetchall()}
        assert cols["storage_status"].upper() == "VARCHAR(24)"


@pytest.mark.parametrize(
    "tamper_sql",
    [
        "CREATE TABLE extra_table (id INTEGER PRIMARY KEY)",
        "ALTER TABLE datasets ADD COLUMN unexpected_col TEXT",
        "DROP INDEX ix_saved_analyses_dataset_id",
        "CREATE TABLE pipelines (id VARCHAR(36) PRIMARY KEY)",
    ],
)
def test_incompatible_db_is_refused_without_stamping(tmp_path: Path, tamper_sql: str):
    db_path = tmp_path / "tampered.db"
    _create_v010_db(db_path, seed_rows=False)

    with sqlite3.connect(db_path) as conn:
        conn.execute(tamper_sql)
        conn.commit()

    check = verify_v010_baseline_schema(db_path)
    assert not check.ok
    assert check.differences

    with pytest.raises(IncompatibleSchemaError):
        migrate_database(db_path)

    with sqlite3.connect(db_path) as conn:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "alembic_version" not in tables


def test_downgrade_from_0002_restores_v010_schema(tmp_path: Path):
    db_path = tmp_path / "roundtrip.db"
    migrate_database(db_path)

    cfg = build_alembic_config(db_path)
    command.downgrade(cfg, "0001_baseline")

    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE alembic_version")
        conn.commit()

    check = verify_v010_baseline_schema(db_path)
    assert check.ok, check.differences


def test_wal_safe_backup_preserves_committed_wal_data(tmp_path: Path):
    db_path = tmp_path / "wal_src.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT)")
        conn.execute("INSERT INTO items (label) VALUES ('from-wal')")
        conn.commit()

        # Backup while WAL connection is active.
        bak_path = backup_sqlite_db(db_path, backup_dir=tmp_path / "backups")

    with sqlite3.connect(bak_path) as check:
        assert check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert check.execute("SELECT label FROM items").fetchall() == [("from-wal",)]


@pytest.mark.skipif(not DATABASE_FILE.exists(), reason="Local data/app.db not present")
def test_migration_against_copy_of_real_local_db(tmp_path: Path):
    copied_db = backup_sqlite_db(DATABASE_FILE, backup_dir=tmp_path)

    with sqlite3.connect(f"file:{copied_db}?mode=ro", uri=True) as before:
        has_alembic = before.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
        ).fetchone()
        if has_alembic is not None:
            rev_row = before.execute("SELECT version_num FROM alembic_version").fetchone()
            rev = rev_row[0] if rev_row else None
            pytest.skip(
                f"Local data/app.db is already migrated (alembic_version={rev!r}); "
                "self-contained v0.1.0 baseline upgrade is covered by "
                "test_sanitized_v010_fixture_stamps_and_upgrades_preserving_data."
            )

        counts_before = {
            t: before.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            for t in ("datasets", "conversations", "conversation_messages", "saved_analyses")
        }

    check = verify_v010_baseline_schema(copied_db)
    assert check.ok, check.differences

    outcome = migrate_database(copied_db)
    assert outcome == "v010_stamped_and_upgraded"

    with sqlite3.connect(f"file:{copied_db}?mode=ro", uri=True) as after:
        assert after.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        counts_after = {
            t: after.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            for t in ("datasets", "conversations", "conversation_messages", "saved_analyses")
        }
        assert counts_after == counts_before
        assert after.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0002_etl_duckdb"


def test_startup_fresh_db_uses_alembic_not_create_all(tmp_path: Path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.etl.duckdb_store import DuckDBStore
    from app.main import initialize_database_on_startup

    db_path = tmp_path / "fresh.db"
    eng = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    store = DuckDBStore(db_path=tmp_path / "fresh.duckdb", temp_dir=tmp_path / "tmp")
    try:
        etl_ready = initialize_database_on_startup(eng, store, factory)
        assert etl_ready is True
        assert store.is_open is True
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
            rev = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            assert rev == ("0002_etl_duckdb",)
    finally:
        store.shutdown(grace_seconds=2.0)
        eng.dispose()


def test_startup_v010_db_is_left_unmodified(tmp_path: Path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.etl.duckdb_store import DuckDBStore
    from app.main import initialize_database_on_startup

    db_path = tmp_path / "legacy.db"
    _create_v010_db(db_path, seed_rows=True)
    eng = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    store = DuckDBStore(db_path=tmp_path / "legacy.duckdb", temp_dir=tmp_path / "tmp")
    try:
        etl_ready = initialize_database_on_startup(eng, store, factory)
        assert etl_ready is False
        assert store.is_open is False
        check = verify_v010_baseline_schema(db_path)
        assert check.ok, check.differences
    finally:
        store.shutdown(grace_seconds=2.0)
        eng.dispose()


def test_startup_refuses_incompatible_and_stale_revision_dbs(tmp_path: Path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.etl.duckdb_store import DuckDBStore
    from app.main import initialize_database_on_startup

    # 1. Unversioned incompatible DB.
    bad_db = tmp_path / "incompatible.db"
    with sqlite3.connect(bad_db) as conn:
        conn.execute("CREATE TABLE mystery (id INTEGER PRIMARY KEY)")
    eng_bad = create_engine(f"sqlite+pysqlite:///{bad_db.as_posix()}")
    store_bad = DuckDBStore(db_path=tmp_path / "bad.duckdb", temp_dir=tmp_path / "t1")
    try:
        with pytest.raises(IncompatibleSchemaError, match="incompatible unversioned"):
            initialize_database_on_startup(
                eng_bad, store_bad, sessionmaker(bind=eng_bad)
            )
        assert store_bad.is_open is False
    finally:
        store_bad.shutdown(grace_seconds=2.0)
        eng_bad.dispose()

    # 2. Stamped at old Alembic revision (behind head).
    stale_db = tmp_path / "stale.db"
    _create_v010_db(stale_db)
    command.stamp(build_alembic_config(stale_db), "0001_baseline")
    eng_stale = create_engine(f"sqlite+pysqlite:///{stale_db.as_posix()}")
    store_stale = DuckDBStore(db_path=tmp_path / "stale.duckdb", temp_dir=tmp_path / "t2")
    try:
        with pytest.raises(IncompatibleSchemaError, match="does not match expected head"):
            initialize_database_on_startup(
                eng_stale, store_stale, sessionmaker(bind=eng_stale)
            )
        assert store_stale.is_open is False
    finally:
        store_stale.shutdown(grace_seconds=2.0)
        eng_stale.dispose()
