import threading
import time
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.analytics.executor import execute_analysis
from app.etl.duckdb_store import DuckDBStore, StorageBusyError, WriterPreferringRWLock
from app.etl.engine import (
    _prune_old_runs,
    execute_pipeline_ingest,
    execute_pipeline_run,
    preview_pipeline,
)
from app.etl.quality import PipelineExecutionError
from app.etl.recovery import reconcile_on_startup
from app.etl.schemas import (
    CastTypeStep,
    DeduplicateStep,
    DropColumnsStep,
    FilterRowsStep,
    PipelineCreateRequest,
    StrictFilterSpec,
    TrimStringsStep,
)
from app.etl.service import create_pipeline, delete_pipeline
from app.etl.sql_safety import generate_table_name
from app.models.conversation import Conversation
from app.models.dataset import Dataset
from app.models.message import Message  # noqa: F401
from app.models.pending_cleanup import PendingCleanup
from app.models.pipeline import Pipeline
from app.models.pipeline_run import PipelineRun
from app.models.saved_analysis import SavedAnalysis
from app.schemas.analysis import AnalysisRequest, MetricSpec
from app.services.dataset_io import (
    delete_dataset_artifacts,
    read_dataset_df,
    read_pipeline_input_df,
)
from app.services.profiling_service import profile_dataframe

MESSY_CSV = (
    b"id,name,email,amount\n"
    b"001, Alice ,a@example.com,10\n"
    b"002,alice,b@example.com,bad\n"
    b"003,Bob,c@example.com,20\n"
)


@pytest.fixture
def env(tmp_path: Path):
    db_path = tmp_path / "app.db"
    duck_path = tmp_path / "analytics.duckdb"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()

    engine = create_engine(
        f"sqlite+pysqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    from app.db.session import Base

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    store = DuckDBStore(db_path=duck_path, temp_dir=tmp_path / "duck_tmp")
    store.open()

    try:
        yield factory, engine, store, upload_dir
    finally:
        store.shutdown(grace_seconds=2.0)
        engine.dispose()


def _seed_legacy_csv(factory, upload_dir: Path, data: bytes = MESSY_CSV) -> str:
    ds_id = str(uuid4())
    (upload_dir / f"{ds_id}.csv").write_bytes(data)
    with factory() as db:
        db.add(
            Dataset(
                id=ds_id,
                filename="legacy.csv",
                row_count=3,
                column_count=4,
                layer="raw",
                storage_backend="csv",
                storage_status="ok",
                duckdb_table=None,
                ingestion_mode="raw",
            )
        )
        db.commit()
    return ds_id


def test_etl_ingest_privacy_and_nan_becomes_sql_null(env):
    factory, _, store, upload_dir = env
    steps = [
        DropColumnsStep(columns=["email"]),
        CastTypeStep(column="amount", target_type="float", on_error="null"),
    ]

    with factory() as db:
        outcome = execute_pipeline_ingest(
            MESSY_CSV,
            "customers.csv",
            "etl",
            steps,
            db,
            upload_dir=upload_dir,
            store=store,
        )

    assert outcome.run.status == "succeeded"
    assert outcome.run.source_dataset_id is None
    assert outcome.run.source_dataset_available == 0
    assert outcome.run.output_dataset_available == 1
    assert outcome.output_dataset.parent_dataset_id is None
    assert outcome.output_dataset.storage_backend == "duckdb"
    assert outcome.output_dataset.ingestion_mode == "etl"

    # No persistent raw CSV and no raw.* DuckDB table created.
    assert list(upload_dir.iterdir()) == []
    with store.read_session() as conn:
        assert store.list_schema_tables(conn, "raw") == []
        null_flags = conn.execute(
            f'SELECT "amount" IS NULL, isnan("amount") '
            f'FROM {outcome.output_dataset.duckdb_table} ORDER BY "_row_id"'
        ).fetchall()
    assert null_flags == [(False, False), (True, None), (False, False)]


def test_elt_ingest_and_chained_runs_with_v010_compatibility(env):
    factory, _, store, upload_dir = env
    steps_b = [
        TrimStringsStep(columns=["name"], case="lower"),
        CastTypeStep(column="amount", target_type="int", on_error="null"),
    ]
    with factory() as db:
        out_b = execute_pipeline_ingest(
            MESSY_CSV,
            "raw_sales.csv",
            "elt",
            steps_b,
            db,
            output_name="stage_b",
            upload_dir=upload_dir,
            store=store,
        )
        assert out_b.source_dataset is not None
        raw_id = out_b.source_dataset.id
        b_id = out_b.output_dataset.id

        # Second independent pipeline on same raw dataset preserves raw untouched.
        out_b2 = execute_pipeline_run(
            raw_id,
            "elt",
            [DeduplicateStep(subset=["id"], keep="first")],
            db,
            output_name="stage_b2",
            upload_dir=upload_dir,
            store=store,
        )
        assert out_b2.output_dataset.parent_dataset_id == raw_id

        # Chained run B -> C on DuckDB processed table.
        out_c = execute_pipeline_run(
            b_id,
            "etl",
            [DeduplicateStep(subset=["name"], keep="last")],
            db,
            output_name="stage_c",
            upload_dir=upload_dir,
            store=store,
        )
        c_id = out_c.output_dataset.id
        assert out_c.output_dataset.parent_dataset_id == b_id

        # Public bridge strips _row_id and powers Analysis + Profile seamlessly.
        df_public = read_dataset_df(c_id, db, upload_dir=upload_dir, store=store)
        assert "_row_id" not in df_public.columns
        assert str(df_public["amount"].dtype) == "Int64"
        profile = profile_dataframe(df_public)
        assert profile["row_count"] == 2
        plan = AnalysisRequest(
            dataset_id=c_id,
            group_by=["name"],
            metrics=[MetricSpec(column="id", aggregation="count", alias="cnt")],
        )
        analysis = execute_analysis(df_public, plan)
        assert analysis["returned_rows"] == 2

        # Internal pipeline reader preserves _row_id.
        df_internal, schema = read_pipeline_input_df(
            c_id, db, upload_dir=upload_dir, store=store
        )
        assert "_row_id" in df_internal.columns
        assert df_internal["_row_id"].tolist() == [1, 2]
        assert schema["amount"] == "int"


def test_elt_ingest_transform_failure_rolls_back_all_artifacts(env):
    factory, _, store, upload_dir = env
    steps = [CastTypeStep(column="amount", target_type="int", on_error="fail")]

    with factory() as db:
        with pytest.raises(PipelineExecutionError):
            execute_pipeline_ingest(
                MESSY_CSV,
                "bad.csv",
                "elt",
                steps,
                db,
                upload_dir=upload_dir,
                store=store,
            )

        assert db.scalars(select(Dataset)).all() == []
        run = db.scalars(select(PipelineRun)).one()
        assert run.status == "failed"
        assert run.is_new_source_upload == 1
        assert run.source_dataset_available == 0
        assert run.output_dataset_available == 0

    assert list(upload_dir.iterdir()) == []
    with store.read_session() as conn:
        assert store.list_schema_tables(conn, "raw") == []
        assert store.list_schema_tables(conn, "processed") == []


def test_existing_csv_elt_finalization_failure_rolls_back_new_raw_only(env):
    factory, engine, store, upload_dir = env
    src_id = _seed_legacy_csv(factory, upload_dir)
    raw_ref = generate_table_name("raw", "ds", src_id)

    def fail_final_insert(_conn, _cursor, stmt, _params, _ctx, _many):
        if "INSERT INTO datasets" in stmt:
            raise RuntimeError("simulated sqlite commit error")

    event.listen(engine, "before_cursor_execute", fail_final_insert)
    try:
        with factory() as db, pytest.raises(RuntimeError, match="simulated sqlite"):
            execute_pipeline_run(
                src_id,
                "elt",
                [],
                db,
                upload_dir=upload_dir,
                store=store,
            )
    finally:
        event.remove(engine, "before_cursor_execute", fail_final_insert)

    with factory() as db:
        src = db.get(Dataset, src_id)
        assert src is not None
        assert src.storage_backend == "csv"
        assert src.duckdb_table is None
        assert (upload_dir / f"{src_id}.csv").exists()

    with store.read_session() as conn:
        assert not store.table_exists(conn, raw_ref)
        assert store.list_schema_tables(conn, "processed") == []

    # Now succeed -> upgrades source to csv+duckdb; subsequent failure keeps raw.
    with factory() as db:
        execute_pipeline_run(src_id, "elt", [], db, upload_dir=upload_dir, store=store)
        with pytest.raises(PipelineExecutionError):
            execute_pipeline_run(
                src_id,
                "elt",
                [CastTypeStep(column="amount", target_type="int", on_error="fail")],
                db,
                upload_dir=upload_dir,
                store=store,
            )

    with store.read_session() as conn:
        assert store.table_exists(conn, raw_ref)


def test_recursive_lineage_delete_and_pipeline_preservation(env):
    factory, _, store, upload_dir = env
    unrelated_id = _seed_legacy_csv(factory, upload_dir)

    with factory() as db:
        out_b = execute_pipeline_ingest(
            MESSY_CSV, "root.csv", "elt", [], db, upload_dir=upload_dir, store=store
        )
        root_id = out_b.source_dataset.id
        b_id = out_b.output_dataset.id
        out_c = execute_pipeline_run(
            b_id, "elt", [], db, upload_dir=upload_dir, store=store
        )
        c_id = out_c.output_dataset.id

        # Attach saved pipeline, chat, saved analysis.
        pipe = create_pipeline(
            db,
            PipelineCreateRequest(
                name="Reusable",
                default_mode="elt",
                source_dataset_id=root_id,
                steps=[],
            ),
        )
        db.add(Conversation(id=str(uuid4()), dataset_id=b_id, title="Chat B"))
        db.add(SavedAnalysis(id=str(uuid4()), dataset_id=c_id, name="Plan C", plan_json="{}"))
        db.commit()

        # Non-cascade DELETE A returns 409 listing B and C.
        with pytest.raises(HTTPException) as exc_info:
            delete_dataset_artifacts(
                root_id, db, cascade=False, upload_dir=upload_dir, store=store
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == "has_dependents"
        dep_ids = {d["id"] for d in exc_info.value.detail["dependents"]}
        assert dep_ids == {b_id, c_id}

        # Cascade DELETE A removes A, B, C, DuckDB tables, CSV, chats, saved plans.
        delete_dataset_artifacts(
            root_id, db, cascade=True, upload_dir=upload_dir, store=store
        )

        assert db.get(Dataset, root_id) is None
        assert db.get(Dataset, b_id) is None
        assert db.get(Dataset, c_id) is None
        assert db.get(Dataset, unrelated_id) is not None
        assert db.scalars(select(Conversation)).all() == []
        assert db.scalars(select(SavedAnalysis)).all() == []

        # Pipeline template preserved (source_dataset_id nulled) and runs preserved.
        reloaded_pipe = db.get(Pipeline, pipe.id)
        assert reloaded_pipe is not None
        assert reloaded_pipe.source_dataset_id is None
        runs = db.scalars(select(PipelineRun)).all()
        assert len(runs) == 2
        assert all(r.output_dataset_available == 0 for r in runs)

        # Deleting pipeline sets pipeline_runs.pipeline_id = None.
        delete_pipeline(db, reloaded_pipe)
        assert db.get(Pipeline, pipe.id) is None

    assert not (upload_dir / f"{root_id}.csv").exists()
    assert (upload_dir / f"{unrelated_id}.csv").exists()
    with store.read_session() as conn:
        assert store.list_schema_tables(conn, "raw") == []
        assert store.list_schema_tables(conn, "processed") == []


def test_delete_missing_csv_unexpected_csv_and_repair_required(env):
    factory, _, store, upload_dir = env

    # 1. missing_csv dataset deletes cleanly (still drops valid DuckDB table).
    with factory() as db:
        out = execute_pipeline_ingest(
            MESSY_CSV, "m.csv", "elt", [], db, upload_dir=upload_dir, store=store
        )
        src_id = out.source_dataset.id
        child_id = out.output_dataset.id
        (upload_dir / f"{src_id}.csv").unlink()

        delete_dataset_artifacts(
            src_id, db, cascade=True, upload_dir=upload_dir, store=store
        )
        assert db.get(Dataset, src_id) is None
        assert db.get(Dataset, child_id) is None

    # 2. unexpected_csv processed dataset preserves unexpected CSV, deletes DuckDB table.
    with factory() as db:
        out = execute_pipeline_ingest(
            MESSY_CSV, "u.csv", "etl", [], db, upload_dir=upload_dir, store=store
        )
        proc_id = out.output_dataset.id
        unexpected_path = upload_dir / f"{proc_id}.csv"
        unexpected_path.write_bytes(b"unexpected")
        out.output_dataset.storage_status = "unexpected_csv"
        db.commit()

        delete_dataset_artifacts(
            proc_id, db, cascade=True, upload_dir=upload_dir, store=store
        )
        assert db.get(Dataset, proc_id) is None
        assert unexpected_path.read_bytes() == b"unexpected"

    # 3. invalid_table_ref / invalid_storage_state aborts cascade with 409 repair_required.
    with factory() as db:
        bad_id = _seed_legacy_csv(factory, upload_dir)
        bad_ds = db.get(Dataset, bad_id)
        bad_ds.storage_status = "invalid_table_ref"
        db.commit()

        with pytest.raises(HTTPException) as exc_info:
            delete_dataset_artifacts(
                bad_id, db, cascade=True, upload_dir=upload_dir, store=store
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == "repair_required"
        assert (upload_dir / f"{bad_id}.csv").exists()


def test_startup_recovery_all_scenarios(env):
    factory, _, store, upload_dir = env

    # 1. .deleting restored when dataset row exists and no cleanup row.
    surviving_id = _seed_legacy_csv(factory, upload_dir)
    staged_restore = upload_dir / f".{surviving_id}.{'a' * 32}.deleting"
    (upload_dir / f"{surviving_id}.csv").replace(staged_restore)

    # 2. .deleting finished when dataset deleted and cleanup row exists.
    deleted_id = str(uuid4())
    staged_finish = upload_dir / f".{deleted_id}.{'b' * 32}.deleting"
    staged_finish.write_bytes(b"gone")

    # 3. Abandoned new-ELT upload CSV + raw table (is_new_source_upload=1).
    abandoned_src_id = str(uuid4())
    abandoned_csv = upload_dir / f"{abandoned_src_id}.csv"
    abandoned_csv.write_bytes(MESSY_CSV)
    abandoned_raw = generate_table_name("raw", "ds", abandoned_src_id)
    abandoned_out = generate_table_name("processed", "ds", str(uuid4()))

    # 4. Existing CSV source with orphaned newly materialized raw table.
    existing_csv_id = _seed_legacy_csv(factory, upload_dir)
    existing_csv_raw = generate_table_name("raw", "ds", existing_csv_id)

    # 5. Dataset referencing missing DuckDB table + invalid storage combo.
    missing_tbl_id = str(uuid4())
    missing_tbl_ref = generate_table_name("processed", "ds", missing_tbl_id)
    invalid_combo_id = str(uuid4())

    # 6. Orphan temp table + orphan permanent processed table.
    orphan_tmp = generate_table_name("processed", "_tmp", str(uuid4()))
    orphan_perm = generate_table_name("processed", "ds", str(uuid4()))

    with store.write_session() as conn:
        for t in (abandoned_raw, existing_csv_raw, abandoned_out, orphan_tmp, orphan_perm):
            conn.execute(f"CREATE TABLE {t} AS SELECT 0::BIGINT AS _row_id")

    with factory() as db:
        db.add(
            PendingCleanup(
                id=str(uuid4()),
                target_type="csv_file",
                target_ref=staged_finish.name,
                reason="test_delete",
            )
        )
        db.add(
            PipelineRun(
                id=str(uuid4()),
                source_dataset_id=abandoned_src_id,
                output_dataset_id=str(uuid4()),
                intended_raw_table=abandoned_raw,
                intended_staging_table=orphan_tmp,
                intended_output_table=abandoned_out,
                is_new_source_upload=1,
                mode="elt",
                status="staging",
                steps_json="[]",
            )
        )
        db.add(
            PipelineRun(
                id=str(uuid4()),
                source_dataset_id=existing_csv_id,
                output_dataset_id=str(uuid4()),
                intended_raw_table=existing_csv_raw,
                intended_staging_table=generate_table_name("processed", "_tmp", str(uuid4())),
                intended_output_table=generate_table_name("processed", "ds", str(uuid4())),
                is_new_source_upload=0,
                mode="elt",
                status="promoting",
                steps_json="[]",
            )
        )
        db.add(
            Dataset(
                id=missing_tbl_id,
                filename="missing.csv",
                row_count=1,
                column_count=1,
                layer="processed",
                storage_backend="duckdb",
                duckdb_table=missing_tbl_ref,
                ingestion_mode="etl",
            )
        )
        db.add(
            Dataset(
                id=invalid_combo_id,
                filename="invalid.csv",
                row_count=1,
                column_count=1,
                layer="raw",
                storage_backend="duckdb",
                duckdb_table=None,
                ingestion_mode="raw",
            )
        )
        db.commit()

    with factory() as db:
        rep = reconcile_on_startup(db, store, upload_dir=upload_dir)

    assert staged_restore.name in rep.restored_csvs
    assert (upload_dir / f"{surviving_id}.csv").exists()
    assert staged_finish.name in rep.unlinked_deleting_csvs
    assert not staged_finish.exists()
    assert f"{abandoned_src_id}.csv" in rep.abandoned_upload_csvs_removed
    assert (upload_dir / f"{existing_csv_id}.csv").exists()  # existing CSV untouched!
    assert orphan_tmp in rep.dropped_temp_tables
    assert orphan_perm in rep.dropped_orphan_tables
    assert existing_csv_raw in rep.dropped_orphan_tables
    assert abandoned_out in rep.dropped_orphan_tables

    with factory() as db:
        assert db.get(Dataset, missing_tbl_id).storage_status == "missing_table"
        assert db.get(Dataset, invalid_combo_id).storage_status == "invalid_storage_state"


def test_writer_preferring_rwlock_and_reader_revalidation(env):
    lock = WriterPreferringRWLock()
    events: list[str] = []

    lock.acquire_read(timeout=1.0)
    lock.acquire_read(timeout=1.0)  # Concurrent readers allowed.

    def waiting_writer():
        lock.acquire_write(timeout=2.0)
        events.append("writer")
        time.sleep(0.05)
        lock.release_write()

    def blocked_reader():
        time.sleep(0.02)
        lock.acquire_read(timeout=2.0)
        events.append("reader")
        lock.release_read()

    t_w = threading.Thread(target=waiting_writer)
    t_r = threading.Thread(target=blocked_reader)
    t_w.start()
    t_r.start()
    time.sleep(0.06)
    lock.release_read()
    lock.release_read()
    t_w.join(timeout=2.0)
    t_r.join(timeout=2.0)
    assert events == ["writer", "reader"]

    # Timeout raises StorageBusyError.
    lock.acquire_write(timeout=1.0)
    try:
        with pytest.raises(StorageBusyError):
            lock.acquire_read(timeout=0.05)
    finally:
        lock.release_write()


def test_preview_isolation_and_zero_row_returns_ok(env):
    factory, _, store, upload_dir = env
    src_id = _seed_legacy_csv(factory, upload_dir)
    steps = [
        FilterRowsStep(
            filter=StrictFilterSpec(column="name", operator="eq", value="nobody")
        )
    ]

    with factory() as db:
        res = preview_pipeline(
            src_id, "elt", steps, db, upload_dir=upload_dir, store=store
        )
        assert res.validation_report.rows_out == 0
        assert res.after_rows == []
        assert any("0 rows" in w for w in res.warnings)
        assert db.scalars(select(PipelineRun)).all() == []

    with store.read_session() as conn:
        assert store.list_schema_tables(conn, "raw") == []
        assert store.list_schema_tables(conn, "processed") == []


def test_bounded_run_history_pruning(env):
    factory, _, _, _ = env
    with factory() as db:
        for i in range(505):
            db.add(
                PipelineRun(
                    id=str(uuid4()),
                    intended_staging_table=generate_table_name("processed", "_tmp", str(uuid4())),
                    intended_output_table=generate_table_name("processed", "ds", str(uuid4())),
                    mode="etl",
                    status="succeeded",
                    steps_json="[]",
                    started_at=f"2026-12-20T00:{i // 60:02d}:{i % 60:02d}+00:00",
                )
            )
        db.commit()
        _prune_old_runs(db)
        db.commit()
        assert len(db.scalars(select(PipelineRun)).all()) == 500
