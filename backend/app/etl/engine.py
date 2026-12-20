from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import (
    DUCKDB_LOCK_TIMEOUT_SEC,
    MAX_COLUMNS,
    MAX_RETAINED_TERMINAL_RUNS,
    MAX_ROWS,
    PIPELINE_TIMEOUT_SEC,
    PREVIEW_MAX_CELL_CHARS,
    PREVIEW_MAX_INPUT_ROWS,
    PREVIEW_MAX_OUTPUT_ROWS,
    PREVIEW_MAX_RESPONSE_BYTES,
    UPLOAD_DIR,
)
from app.etl.arrow_io import (
    duckdb_table_to_pandas,
    pandas_to_arrow_table,
    write_arrow_table_to_duckdb,
)
from app.etl.csv_contract import CsvValidationError, validate_canonical_csv
from app.etl.duckdb_runner import (
    execute_steps_duckdb,
    load_canonical_csv_duckdb,
)
from app.etl.duckdb_store import DuckDBStore, get_duckdb_store
from app.etl.pandas_runner import (
    execute_steps_pandas,
    load_canonical_csv_pandas,
)
from app.etl.quality import PipelineExecutionError, PipelineTimeoutError
from app.etl.schemas import (
    LogicalType,
    PipelineMode,
    PipelineStep,
    ValidationReport,
)
from app.etl.service import serialize_steps
from app.etl.sql_safety import generate_table_name, quote_identifier, quote_table_ref
from app.etl.validator import PipelineValidationError, validate_pipeline_steps
from app.models.dataset import Dataset
from app.models.pending_cleanup import PendingCleanup
from app.models.pipeline_run import PipelineRun, utc_now

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreviewResult:
    dataset_id: str
    mode: PipelineMode
    sample_limited: bool
    sampled_rows: int
    total_rows: int
    preview_truncated: bool
    before_columns: list[dict[str, str]]
    after_columns: list[dict[str, str]]
    before_rows: list[dict[str, object]]
    after_rows: list[dict[str, object]]
    validation_report: ValidationReport
    warnings: list[str]


@dataclass(frozen=True)
class RunOutcome:
    run: PipelineRun
    output_dataset: Dataset
    source_dataset: Dataset | None
    validation_report: ValidationReport


def _truncate_preview_rows(
    df: pd.DataFrame,
    *,
    max_rows: int | None = None,
    max_bytes: int | None = None,
) -> tuple[list[dict[str, object]], bool]:
    """Serialize bounded preview rows without _row_id, capping cells and bytes."""
    effective_max_rows = PREVIEW_MAX_OUTPUT_ROWS if max_rows is None else max_rows
    effective_max_bytes = PREVIEW_MAX_RESPONSE_BYTES if max_bytes is None else max_bytes
    visible_cols = [c for c in df.columns if c != "_row_id"]
    truncated = len(df) > effective_max_rows
    subset = df[visible_cols].head(effective_max_rows)

    raw_rows = json.loads(
        subset.to_json(orient="records", date_format="iso")
    )

    out_rows: list[dict[str, object]] = []
    byte_total = 2  # []
    for row in raw_rows:
        cleaned: dict[str, object] = {}
        for k, v in row.items():
            if isinstance(v, str) and len(v) > PREVIEW_MAX_CELL_CHARS:
                cleaned[k] = v[:PREVIEW_MAX_CELL_CHARS] + "..."
                truncated = True
            else:
                cleaned[k] = v
        encoded_size = len(json.dumps(cleaned)) + 1
        if out_rows and byte_total + encoded_size > effective_max_bytes:
            truncated = True
            break
        out_rows.append(cleaned)
        byte_total += encoded_size

    return out_rows, truncated


def _schema_to_column_list(schema: dict[str, LogicalType]) -> list[dict[str, str]]:
    return [{"name": name, "dtype": dtype} for name, dtype in schema.items()]


def _infer_logical_from_df(df: pd.DataFrame) -> dict[str, LogicalType]:
    schema: dict[str, LogicalType] = {}
    for col in df.columns:
        if col == "_row_id":
            continue
        dtype = df[col].dtype
        dtype_str = str(dtype)
        if dtype_str in {"Int64", "int64"}:
            schema[col] = "int"
        elif dtype_str in {"float64", "Float64"}:
            schema[col] = "float"
        elif dtype_str in {"boolean", "bool"}:
            schema[col] = "bool"
        elif dtype_str.startswith("datetime64"):
            schema[col] = "timestamp"
        elif dtype_str == "object":
            non_null = [v for v in df[col].tolist() if v is not None and not pd.isna(v)]
            if non_null and all(type(v).__name__ == "date" for v in non_null):
                schema[col] = "date"
            else:
                schema[col] = "string"
        else:
            schema[col] = "string"
    return schema


def _enqueue_cleanup(
    db: Session,
    target_type: str,
    target_ref: str,
    reason: str,
) -> None:
    db.add(
        PendingCleanup(
            id=str(uuid4()),
            target_type=target_type,
            target_ref=target_ref,
            reason=reason,
        )
    )


def _prune_old_runs(db: Session) -> None:
    """Bounded audit retention: keep all active + dataset-referenced runs plus
    up to MAX_RETAINED_TERMINAL_RUNS (500) most recent unreferenced terminal runs.
    """
    referenced_ids = {
        row
        for row in db.scalars(
            select(Dataset.pipeline_run_id).where(Dataset.pipeline_run_id.is_not(None))
        ).all()
        if row
    }

    terminal_runs = db.scalars(
        select(PipelineRun)
        .where(PipelineRun.status.in_(("succeeded", "failed")))
        .order_by(PipelineRun.started_at.desc(), PipelineRun.id.desc())
    ).all()

    unreferenced = [r for r in terminal_runs if r.id not in referenced_ids]
    for old_run in unreferenced[MAX_RETAINED_TERMINAL_RUNS:]:
        db.delete(old_run)


def _mark_run_failed_with_cleanups(
    db: Session,
    run: PipelineRun,
    error_message: str,
    cleanups: list[tuple[str, str, str]],
) -> None:
    """Persist failed run status and any failed-cleanup entries atomically."""
    db.rollback()
    run_row = db.get(PipelineRun, run.id)
    if run_row is not None and run_row.status not in {"succeeded", "failed"}:
        run_row.status = "failed"
        run_row.error_message = error_message[:500]
        run_row.finished_at = utc_now()
        run_row.output_dataset_available = 0
        if run_row.is_new_source_upload == 1:
            run_row.source_dataset_available = 0
    for target_type, target_ref, reason in cleanups:
        _enqueue_cleanup(db, target_type, target_ref, reason)
    _prune_old_runs(db)
    db.commit()


def _safe_drop_or_collect(
    conn,
    store: DuckDBStore,
    table_ref: str | None,
    reason: str,
    cleanups: list[tuple[str, str, str]],
) -> None:
    if not table_ref:
        return
    try:
        store.drop_table(conn, table_ref)
    except Exception:  # noqa: BLE001
        logger.warning("Failed immediate drop of %s; queueing retry.", table_ref)
        cleanups.append(("duckdb_table", table_ref, reason))


def _safe_unlink_or_collect(
    path: Path | None,
    ref: str | None,
    reason: str,
    cleanups: list[tuple[str, str, str]],
) -> None:
    if path is None or ref is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Failed immediate unlink of %s; queueing retry.", ref)
        cleanups.append(("csv_file", ref, reason))


def _run_with_duckdb_timeout(conn, timeout_sec: float, fn):
    timed_out = threading.Event()

    def _on_timeout() -> None:
        timed_out.set()
        try:
            conn.interrupt()
        except Exception:
            logger.debug("DuckDB timeout interrupt ignored.", exc_info=True)

    timer = threading.Timer(timeout_sec, _on_timeout)
    timer.daemon = True
    timer.start()
    try:
        return fn()
    except Exception as exc:
        if timed_out.is_set():
            raise PipelineTimeoutError("Pipeline execution timed out.") from exc
        raise
    finally:
        timer.cancel()


def preview_pipeline(
    dataset_id: str,
    mode: PipelineMode,
    steps: list[PipelineStep],
    db: Session,
    *,
    upload_dir: Path = UPLOAD_DIR,
    store: DuckDBStore | None = None,
    timeout_sec: float = PIPELINE_TIMEOUT_SEC,
) -> PreviewResult:
    """Zero-write dry-run preview over at most PREVIEW_MAX_INPUT_ROWS (10,000)."""
    active_store = get_duckdb_store() if store is None else store

    with active_store.read_session(timeout=DUCKDB_LOCK_TIMEOUT_SEC) as conn:
        # Lock-first metadata revalidation (prevents stale ORM read vs delete race).
        db.expire_all()
        dataset = db.get(Dataset, dataset_id)
        if dataset is None:
            raise LookupError("Dataset not found.")
        if dataset.storage_status != "ok":
            raise RuntimeError(f"Dataset storage is not healthy ({dataset.storage_status}).")

        if dataset.storage_backend == "csv":
            csv_path = upload_dir / f"{dataset.id}.csv"
            try:
                raw_bytes = csv_path.read_bytes()
            except FileNotFoundError as exc:
                raise RuntimeError("Stored dataset file is missing.") from exc
            except OSError as exc:
                raise OSError("Stored dataset file could not be read.") from exc
            df_full, initial_schema = load_canonical_csv_pandas(raw_bytes)
        else:
            if not dataset.duckdb_table:
                raise RuntimeError("Stored dataset table reference is missing.")
            df_full, initial_schema = duckdb_table_to_pandas(
                conn,
                dataset.duckdb_table,
                include_row_id=True,
            )

    total_rows = len(df_full)
    sample_limited = total_rows > PREVIEW_MAX_INPUT_ROWS
    sample_df = (
        df_full.sort_values("_row_id", kind="stable")
        .head(PREVIEW_MAX_INPUT_ROWS)
        .reset_index(drop=True)
    )
    sampled_rows = len(sample_df)

    validate_pipeline_steps(initial_schema, steps)
    before_rows, before_trunc = _truncate_preview_rows(sample_df)
    warnings: list[str] = []

    if mode == "etl":
        after_df, after_schema, report = execute_steps_pandas(
            sample_df,
            initial_schema,
            steps,
            allow_empty=True,
            deadline=time.monotonic() + timeout_sec,
        )
    else:
        mem_conn = active_store.open_memory_preview_conn()
        try:
            src_ref = "raw.ds_" + "a" * 32
            stg_ref = "processed._tmp_" + "b" * 32
            arrow_in = pandas_to_arrow_table(sample_df, initial_schema, include_row_id=True)
            write_arrow_table_to_duckdb(mem_conn, arrow_in, src_ref)
            after_schema, report = _run_with_duckdb_timeout(
                mem_conn,
                timeout_sec,
                lambda: execute_steps_duckdb(
                    mem_conn,
                    src_ref,
                    initial_schema,
                    steps,
                    stg_ref,
                    allow_empty=True,
                    deadline=time.monotonic() + timeout_sec,
                ),
            )
            after_df, _ = duckdb_table_to_pandas(
                mem_conn,
                stg_ref,
                list(after_schema.keys()),
                include_row_id=False,
            )
        finally:
            mem_conn.close()

    if report.rows_out == 0:
        warnings.append(
            "Sample produced 0 rows (full dataset may still contain matching rows)."
        )

    after_rows, after_trunc = _truncate_preview_rows(after_df)
    return PreviewResult(
        dataset_id=dataset_id,
        mode=mode,
        sample_limited=sample_limited,
        sampled_rows=sampled_rows,
        total_rows=total_rows,
        preview_truncated=before_trunc or after_trunc,
        before_columns=_schema_to_column_list(initial_schema),
        after_columns=_schema_to_column_list(after_schema),
        before_rows=before_rows,
        after_rows=after_rows,
        validation_report=report,
        warnings=warnings,
    )


def execute_pipeline_ingest(
    file_bytes: bytes,
    original_filename: str,
    mode: PipelineMode,
    steps: list[PipelineStep],
    db: Session,
    *,
    output_name: str | None = None,
    pipeline_id: str | None = None,
    upload_dir: Path = UPLOAD_DIR,
    store: DuckDBStore | None = None,
    timeout_sec: float = PIPELINE_TIMEOUT_SEC,
    max_rows: int = MAX_ROWS,
    max_columns: int = MAX_COLUMNS,
) -> RunOutcome:
    """Ingest a new CSV upload via ETL (no persistent raw) or ELT (raw + SQL).

    Follows strict lock order (DUCKDB_RW_LOCK -> short SQLite tx) and commits
    Dataset metadata + pipeline_runs.status='succeeded' in one SQLite tx.
    """
    active_store = get_duckdb_store() if store is None else store
    started = time.monotonic()

    run_id = str(uuid4())
    output_id = str(uuid4())
    staging_ref = generate_table_name("processed", "_tmp", run_id)
    output_ref = generate_table_name("processed", "ds", output_id)
    is_elt = mode == "elt"
    source_id = str(uuid4()) if is_elt else None
    raw_ref = generate_table_name("raw", "ds", source_id) if source_id else None
    raw_csv_name = f"{source_id}.csv" if source_id else None
    raw_csv_path = (upload_dir / raw_csv_name) if raw_csv_name else None

    with active_store.write_session(timeout=DUCKDB_LOCK_TIMEOUT_SEC) as conn:
        # Step 1: Pre-allocate pipeline_runs in SQLite BEFORE touching DuckDB/disk.
        run = PipelineRun(
            id=run_id,
            pipeline_id=pipeline_id,
            source_dataset_id=source_id,
            output_dataset_id=output_id,
            intended_raw_table=raw_ref,
            intended_staging_table=staging_ref,
            intended_output_table=output_ref,
            source_dataset_available=0,
            output_dataset_available=0,
            is_new_source_upload=1 if is_elt else 0,
            mode=mode,
            status="pending",
            steps_json=serialize_steps(steps),
        )
        db.add(run)
        db.commit()

        cleanups: list[tuple[str, str, str]] = []
        raw_csv_written = False
        raw_table_created = False
        output_promoted = False

        try:
            # Step 2: Validate CSV contract & schema BEFORE staging.
            meta = validate_canonical_csv(
                file_bytes,
                max_rows=max_rows,
                max_columns=max_columns,
            )
            initial_schema: dict[str, LogicalType] = {c: "string" for c in meta.columns}
            validate_pipeline_steps(initial_schema, steps)

            run.status = "staging"
            run.rows_in = meta.row_count
            db.commit()

            deadline = started + timeout_sec

            if is_elt:
                assert raw_csv_path is not None and raw_ref is not None
                upload_dir.mkdir(parents=True, exist_ok=True)
                raw_csv_path.write_bytes(file_bytes)
                raw_csv_written = True

                load_canonical_csv_duckdb(
                    conn,
                    raw_csv_path,
                    raw_ref,
                    max_rows=max_rows,
                    max_columns=max_columns,
                )
                raw_table_created = True

                out_schema, report = _run_with_duckdb_timeout(
                    conn,
                    timeout_sec,
                    lambda: execute_steps_duckdb(
                        conn,
                        raw_ref,
                        initial_schema,
                        steps,
                        staging_ref,
                        allow_empty=False,
                        deadline=deadline,
                    ),
                )
            else:
                df_in, initial_schema = load_canonical_csv_pandas(
                    file_bytes,
                    max_rows=max_rows,
                    max_columns=max_columns,
                )
                df_out, out_schema, report = execute_steps_pandas(
                    df_in,
                    initial_schema,
                    steps,
                    allow_empty=False,
                    deadline=deadline,
                )
                del df_in
                arrow_out = pandas_to_arrow_table(df_out, out_schema, include_row_id=True)
                write_arrow_table_to_duckdb(conn, arrow_out, staging_ref)
                del df_out, arrow_out

            run.status = "validated"
            run.rows_out = report.rows_out
            run.report_json = report.model_dump_json()
            db.commit()

            # Step 3: Promote staging table -> permanent processed table.
            run.status = "promoting"
            db.commit()

            active_store.promote_table(conn, staging_ref, output_ref)
            output_promoted = True

            # Step 4: Single SQLite finalization transaction.
            duration_ms = max(0, int((time.monotonic() - started) * 1000))
            clean_output_name = (output_name or original_filename).strip()[:255] or original_filename

            src_dataset: Dataset | None = None
            if is_elt:
                assert source_id is not None and raw_ref is not None
                src_dataset = Dataset(
                    id=source_id,
                    filename=original_filename[:255],
                    row_count=meta.row_count,
                    column_count=len(meta.columns),
                    layer="raw",
                    storage_backend="csv+duckdb",
                    storage_status="ok",
                    duckdb_table=raw_ref,
                    parent_dataset_id=None,
                    pipeline_run_id=run_id,
                    ingestion_mode="elt",
                )
                db.add(src_dataset)
                db.flush()

            out_dataset = Dataset(
                id=output_id,
                filename=clean_output_name,
                row_count=report.rows_out,
                column_count=len(out_schema),
                layer="processed",
                storage_backend="duckdb",
                storage_status="ok",
                duckdb_table=output_ref,
                parent_dataset_id=source_id,
                pipeline_run_id=run_id,
                ingestion_mode=mode,
            )
            db.add(out_dataset)

            run.status = "succeeded"
            run.source_dataset_available = 1 if is_elt else 0
            run.output_dataset_available = 1
            run.duration_ms = duration_ms
            run.finished_at = utc_now()

            _prune_old_runs(db)
            db.commit()
            db.refresh(out_dataset)
            if src_dataset is not None:
                db.refresh(src_dataset)
            db.refresh(run)

            return RunOutcome(
                run=run,
                output_dataset=out_dataset,
                source_dataset=src_dataset,
                validation_report=report,
            )

        except (CsvValidationError, PipelineValidationError, PipelineExecutionError, PipelineTimeoutError) as exc:
            _safe_drop_or_collect(conn, active_store, staging_ref, "ingest_staging_rollback", cleanups)
            if output_promoted:
                _safe_drop_or_collect(conn, active_store, output_ref, "ingest_output_rollback", cleanups)
            if raw_table_created:
                _safe_drop_or_collect(conn, active_store, raw_ref, "ingest_raw_rollback", cleanups)
            if raw_csv_written:
                _safe_unlink_or_collect(raw_csv_path, raw_csv_name, "ingest_csv_rollback", cleanups)
            _mark_run_failed_with_cleanups(db, run, str(exc), cleanups)
            raise
        except Exception as exc:
            _safe_drop_or_collect(conn, active_store, staging_ref, "ingest_staging_rollback", cleanups)
            if output_promoted:
                _safe_drop_or_collect(conn, active_store, output_ref, "ingest_output_rollback", cleanups)
            if raw_table_created:
                _safe_drop_or_collect(conn, active_store, raw_ref, "ingest_raw_rollback", cleanups)
            if raw_csv_written:
                _safe_unlink_or_collect(raw_csv_path, raw_csv_name, "ingest_csv_rollback", cleanups)
            _mark_run_failed_with_cleanups(
                db, run, f"Pipeline ingest failed ({type(exc).__name__}).", cleanups
            )
            raise


def execute_pipeline_run(
    source_dataset_id: str,
    mode: PipelineMode,
    steps: list[PipelineStep],
    db: Session,
    *,
    output_name: str | None = None,
    pipeline_id: str | None = None,
    upload_dir: Path = UPLOAD_DIR,
    store: DuckDBStore | None = None,
    timeout_sec: float = PIPELINE_TIMEOUT_SEC,
    max_rows: int = MAX_ROWS,
    max_columns: int = MAX_COLUMNS,
) -> RunOutcome:
    """Execute ETL or ELT on an existing dataset (csv, csv+duckdb, or duckdb)."""
    active_store = get_duckdb_store() if store is None else store
    started = time.monotonic()

    run_id = str(uuid4())
    output_id = str(uuid4())
    staging_ref = generate_table_name("processed", "_tmp", run_id)
    output_ref = generate_table_name("processed", "ds", output_id)

    with active_store.write_session(timeout=DUCKDB_LOCK_TIMEOUT_SEC) as conn:
        db.expire_all()
        source_ds = db.get(Dataset, source_dataset_id)
        if source_ds is None:
            raise LookupError("Source dataset not found.")
        if source_ds.storage_status != "ok":
            raise RuntimeError(
                f"Source dataset storage is not healthy ({source_ds.storage_status})."
            )

        is_elt = mode == "elt"
        source_was_csv_only = source_ds.storage_backend == "csv"
        intended_raw_ref = (
            generate_table_name("raw", "ds", source_ds.id)
            if is_elt and source_ds.layer == "raw"
            else None
        )

        # Step 1: Pre-allocate pipeline_runs BEFORE touching DuckDB.
        run = PipelineRun(
            id=run_id,
            pipeline_id=pipeline_id,
            source_dataset_id=source_ds.id,
            output_dataset_id=output_id,
            intended_raw_table=intended_raw_ref,
            intended_staging_table=staging_ref,
            intended_output_table=output_ref,
            source_dataset_available=1,
            output_dataset_available=0,
            is_new_source_upload=0,
            mode=mode,
            status="pending",
            steps_json=serialize_steps(steps),
        )
        db.add(run)
        db.commit()

        cleanups: list[tuple[str, str, str]] = []
        raw_newly_created = False
        output_promoted = False

        try:
            deadline = started + timeout_sec

            if source_was_csv_only:
                csv_path = upload_dir / f"{source_ds.id}.csv"
                file_bytes = csv_path.read_bytes()
                meta = validate_canonical_csv(
                    file_bytes,
                    max_rows=max_rows,
                    max_columns=max_columns,
                )
                initial_schema: dict[str, LogicalType] = {
                    c: "string" for c in meta.columns
                }
                validate_pipeline_steps(initial_schema, steps)

                run.status = "staging"
                run.rows_in = meta.row_count
                db.commit()

                if is_elt:
                    assert intended_raw_ref is not None
                    load_canonical_csv_duckdb(
                        conn,
                        csv_path,
                        intended_raw_ref,
                        max_rows=max_rows,
                        max_columns=max_columns,
                    )
                    raw_newly_created = True
                    out_schema, report = _run_with_duckdb_timeout(
                        conn,
                        timeout_sec,
                        lambda: execute_steps_duckdb(
                            conn,
                            intended_raw_ref,
                            initial_schema,
                            steps,
                            staging_ref,
                            allow_empty=False,
                            deadline=deadline,
                        ),
                    )
                else:
                    df_in, initial_schema = load_canonical_csv_pandas(
                        file_bytes,
                        max_rows=max_rows,
                        max_columns=max_columns,
                    )
                    df_out, out_schema, report = execute_steps_pandas(
                        df_in,
                        initial_schema,
                        steps,
                        allow_empty=False,
                        deadline=deadline,
                    )
                    del df_in
                    arrow_out = pandas_to_arrow_table(
                        df_out, out_schema, include_row_id=True
                    )
                    write_arrow_table_to_duckdb(conn, arrow_out, staging_ref)
                    del df_out, arrow_out
            else:
                assert source_ds.duckdb_table is not None
                df_src, initial_schema = duckdb_table_to_pandas(
                    conn,
                    source_ds.duckdb_table,
                    include_row_id=True,
                )
                validate_pipeline_steps(initial_schema, steps)

                run.status = "staging"
                run.rows_in = len(df_src)
                db.commit()

                if is_elt:
                    del df_src
                    out_schema, report = _run_with_duckdb_timeout(
                        conn,
                        timeout_sec,
                        lambda: execute_steps_duckdb(
                            conn,
                            source_ds.duckdb_table,
                            initial_schema,
                            steps,
                            staging_ref,
                            allow_empty=False,
                            deadline=deadline,
                        ),
                    )
                else:
                    df_out, out_schema, report = execute_steps_pandas(
                        df_src,
                        initial_schema,
                        steps,
                        allow_empty=False,
                        deadline=deadline,
                    )
                    del df_src
                    arrow_out = pandas_to_arrow_table(
                        df_out, out_schema, include_row_id=True
                    )
                    write_arrow_table_to_duckdb(conn, arrow_out, staging_ref)
                    del df_out, arrow_out

            run.status = "validated"
            run.rows_out = report.rows_out
            run.report_json = report.model_dump_json()
            db.commit()

            # Promote staging table -> permanent processed table.
            run.status = "promoting"
            db.commit()
            active_store.promote_table(conn, staging_ref, output_ref)
            output_promoted = True

            # Single SQLite finalization transaction.
            duration_ms = max(0, int((time.monotonic() - started) * 1000))
            clean_output_name = (
                (output_name or f"{source_ds.filename} ({mode.upper()})").strip()[:255]
                or source_ds.filename
            )

            if source_was_csv_only and is_elt and raw_newly_created:
                source_ds.storage_backend = "csv+duckdb"
                source_ds.duckdb_table = intended_raw_ref

            out_dataset = Dataset(
                id=output_id,
                filename=clean_output_name,
                row_count=report.rows_out,
                column_count=len(out_schema),
                layer="processed",
                storage_backend="duckdb",
                storage_status="ok",
                duckdb_table=output_ref,
                parent_dataset_id=source_ds.id,
                pipeline_run_id=run_id,
                ingestion_mode=mode,
            )
            db.add(out_dataset)

            run.status = "succeeded"
            run.output_dataset_available = 1
            run.duration_ms = duration_ms
            run.finished_at = utc_now()

            _prune_old_runs(db)
            db.commit()
            db.refresh(out_dataset)
            db.refresh(source_ds)
            db.refresh(run)

            return RunOutcome(
                run=run,
                output_dataset=out_dataset,
                source_dataset=source_ds,
                validation_report=report,
            )

        except (CsvValidationError, PipelineValidationError, PipelineExecutionError, PipelineTimeoutError) as exc:
            _safe_drop_or_collect(conn, active_store, staging_ref, "run_staging_rollback", cleanups)
            if output_promoted:
                _safe_drop_or_collect(conn, active_store, output_ref, "run_output_rollback", cleanups)
            if raw_newly_created:
                _safe_drop_or_collect(conn, active_store, intended_raw_ref, "run_raw_rollback", cleanups)
            _mark_run_failed_with_cleanups(db, run, str(exc), cleanups)
            raise
        except Exception as exc:
            _safe_drop_or_collect(conn, active_store, staging_ref, "run_staging_rollback", cleanups)
            if output_promoted:
                _safe_drop_or_collect(conn, active_store, output_ref, "run_output_rollback", cleanups)
            if raw_newly_created:
                _safe_drop_or_collect(conn, active_store, intended_raw_ref, "run_raw_rollback", cleanups)
            _mark_run_failed_with_cleanups(
                db, run, f"Pipeline run failed ({type(exc).__name__}).", cleanups
            )
            raise


def get_table_row_count(store: DuckDBStore, table_ref: str) -> int:
    with store.read_session(timeout=DUCKDB_LOCK_TIMEOUT_SEC) as conn:
        q_table = quote_table_ref(table_ref)
        row = conn.execute(f"SELECT COUNT(*) FROM {q_table}").fetchone()
        return int(row[0]) if row else 0


def ensure_row_id_order(store: DuckDBStore, table_ref: str) -> list[int]:
    with store.read_session(timeout=DUCKDB_LOCK_TIMEOUT_SEC) as conn:
        q_table = quote_table_ref(table_ref)
        rid_q = quote_identifier("_row_id")
        rows = conn.execute(
            f"SELECT {rid_q} FROM {q_table} ORDER BY {rid_q} ASC"
        ).fetchall()
        return [int(r[0]) for r in rows]
