from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import UPLOAD_DIR
from app.etl.duckdb_store import DuckDBStore
from app.etl.sql_safety import (
    UnsafeIdentifierError,
    generate_table_name,
    is_canonical_uuid_str,
    validate_csv_cleanup_ref,
    validate_table_ref,
)
from app.models.dataset import Dataset
from app.models.pending_cleanup import PendingCleanup
from app.models.pipeline_run import PipelineRun, utc_now

logger = logging.getLogger(__name__)

NON_TERMINAL_RUN_STATUSES = ("pending", "staging", "validated", "promoting")
DELETING_GLOB_RE = re.compile(r"^\.([a-f0-9-]{36})\.([a-f0-9]{32})\.deleting$")


@dataclass
class RecoveryReport:
    restored_csvs: list[str] = field(default_factory=list)
    unlinked_deleting_csvs: list[str] = field(default_factory=list)
    quarantined_deleting_csvs: list[str] = field(default_factory=list)
    abandoned_upload_csvs_removed: list[str] = field(default_factory=list)
    dropped_temp_tables: list[str] = field(default_factory=list)
    dropped_orphan_tables: list[str] = field(default_factory=list)
    reconciled_failed_runs: list[str] = field(default_factory=list)
    inconsistent_runs: list[str] = field(default_factory=list)
    flagged_datasets: dict[str, str] = field(default_factory=dict)
    cleanups_completed: int = 0
    cleanups_failed: int = 0


def expected_duckdb_table_for(dataset: Dataset) -> str | None:
    if dataset.storage_backend == "csv":
        return None
    if dataset.storage_backend == "csv+duckdb":
        return generate_table_name("raw", "ds", dataset.id)
    if dataset.storage_backend == "duckdb":
        return generate_table_name("processed", "ds", dataset.id)
    return None


def classify_storage_state(
    dataset: Dataset,
    *,
    upload_dir: Path,
    duckdb_tables: set[str],
) -> str:
    """Validate a Dataset row against the frozen Storage State Invariants."""
    layer = dataset.layer
    backend = dataset.storage_backend
    table = dataset.duckdb_table
    mode = dataset.ingestion_mode
    csv_exists = (upload_dir / f"{dataset.id}.csv").exists()

    # Check legal (layer, storage_backend, duckdb_table, ingestion_mode) matrix.
    if layer == "raw" and backend == "csv":
        if table is not None or mode != "raw":
            return "invalid_storage_state"
        return "ok" if csv_exists else "missing_csv"

    if layer == "raw" and backend == "csv+duckdb":
        if mode not in {"raw", "elt"} or table is None:
            return "invalid_storage_state"
        try:
            expected = generate_table_name("raw", "ds", dataset.id)
        except UnsafeIdentifierError:
            return "invalid_table_ref"
        if table != expected:
            return "invalid_table_ref"
        if not csv_exists:
            return "missing_csv"
        if table not in duckdb_tables:
            return "missing_table"
        return "ok"

    if layer == "processed" and backend == "duckdb":
        if mode not in {"etl", "elt"} or table is None:
            return "invalid_storage_state"
        try:
            expected = generate_table_name("processed", "ds", dataset.id)
        except UnsafeIdentifierError:
            return "invalid_table_ref"
        if table != expected:
            return "invalid_table_ref"
        if csv_exists:
            return "unexpected_csv"
        if table not in duckdb_tables:
            return "missing_table"
        return "ok"

    return "invalid_storage_state"


def _parse_deleting_filename(name: str) -> tuple[str, str] | None:
    match = DELETING_GLOB_RE.fullmatch(name)
    if not match:
        return None
    ds_id, nonce = match.groups()
    if not is_canonical_uuid_str(ds_id):
        return None
    return ds_id, nonce


def _safe_drop_table(conn, store: DuckDBStore, table_ref: str) -> bool:
    try:
        validate_table_ref(table_ref)
        store.drop_table(conn, table_ref)
        return True
    except Exception:
        logger.exception("Failed dropping DuckDB table during recovery: %s", table_ref)
        return False


def _reconcile_deleting_files(
    db: Session,
    upload_dir: Path,
    report: RecoveryReport,
) -> None:
    if not upload_dir.exists():
        return

    grouped: dict[str, list[Path]] = {}
    for entry in sorted(upload_dir.iterdir()):
        if not entry.is_file() or not entry.name.endswith(".deleting"):
            continue
        parsed = _parse_deleting_filename(entry.name)
        if parsed is None:
            logger.critical("Ambiguous .deleting file quarantined: %s", entry.name)
            report.quarantined_deleting_csvs.append(entry.name)
            continue
        ds_id, _ = parsed
        grouped.setdefault(ds_id, []).append(entry)

    pending_csv_refs = {
        row.target_ref: row
        for row in db.scalars(
            select(PendingCleanup).where(PendingCleanup.target_type == "csv_file")
        ).all()
    }

    for ds_id, files in grouped.items():
        dataset = db.get(Dataset, ds_id)
        active_csv = upload_dir / f"{ds_id}.csv"

        if len(files) > 1:
            logger.critical(
                "Multiple .deleting files found for dataset %s; leaving untouched.",
                ds_id,
            )
            report.quarantined_deleting_csvs.extend(f.name for f in files)
            continue

        staged = files[0]
        cleanup_row = pending_csv_refs.get(staged.name)

        if dataset is not None and cleanup_row is None:
            if active_csv.exists():
                logger.critical(
                    "Both active CSV and .deleting exist for dataset %s; "
                    "leaving untouched.",
                    ds_id,
                )
                report.quarantined_deleting_csvs.append(staged.name)
            else:
                try:
                    staged.replace(active_csv)
                    report.restored_csvs.append(staged.name)
                    logger.warning(
                        "Restored .deleting CSV for surviving dataset %s.", ds_id
                    )
                except OSError:
                    logger.critical(
                        "Failed restoring .deleting CSV %s for dataset %s.",
                        staged.name,
                        ds_id,
                        exc_info=True,
                    )
                    report.quarantined_deleting_csvs.append(staged.name)
        elif dataset is None and cleanup_row is not None:
            try:
                safe_path = validate_csv_cleanup_ref(staged.name, upload_dir)
                safe_path.unlink(missing_ok=True)
                db.delete(cleanup_row)
                db.commit()
                report.unlinked_deleting_csvs.append(staged.name)
            except Exception:
                db.rollback()
                logger.critical(
                    "Failed finalizing .deleting CSV cleanup: %s",
                    staged.name,
                    exc_info=True,
                )
                report.quarantined_deleting_csvs.append(staged.name)
        else:
            logger.critical(
                "Inconsistent .deleting state for dataset %s (dataset=%s, cleanup=%s); "
                "quarantining for manual review.",
                ds_id,
                dataset is not None,
                cleanup_row is not None,
            )
            report.quarantined_deleting_csvs.append(staged.name)


def process_pending_cleanups(
    db: Session,
    store: DuckDBStore,
    conn,
    upload_dir: Path,
) -> tuple[int, int]:
    """Idempotently process committed pending_cleanups rows under write lock."""
    rows = db.scalars(
        select(PendingCleanup).order_by(PendingCleanup.created_at.asc())
    ).all()
    completed = 0
    failed = 0

    for item in rows:
        try:
            if item.target_type == "duckdb_table":
                validate_table_ref(item.target_ref)
                store.drop_table(conn, item.target_ref)
            elif item.target_type == "csv_file":
                safe_path = validate_csv_cleanup_ref(item.target_ref, upload_dir)
                safe_path.unlink(missing_ok=True)
            else:
                raise UnsafeIdentifierError(f"Unknown cleanup target_type: {item.target_type}")

            db.delete(item)
            db.commit()
            completed += 1
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            item.attempts += 1
            item.last_error = f"{type(exc).__name__}"
            db.commit()
            failed += 1
            logger.warning(
                "Pending cleanup %s (%s) retry failed (%s); attempt=%d.",
                item.id,
                item.target_type,
                type(exc).__name__,
                item.attempts,
            )

    return completed, failed


def reconcile_on_startup(
    db: Session,
    store: DuckDBStore,
    *,
    upload_dir: Path = UPLOAD_DIR,
) -> RecoveryReport:
    """Run deterministic bidirectional startup recovery under exclusive lock.

    Must run BEFORE FastAPI accepts HTTP traffic. Releases the exclusive lock
    cleanly on exit (including exceptions).
    """
    report = RecoveryReport()

    with store.write_session(timeout=30.0, allow_during_startup=True) as conn:
        # 1. Reconcile staged .deleting CSV files first.
        _reconcile_deleting_files(db, upload_dir, report)

        # 2. Reconcile stale non-terminal pipeline_runs.
        stale_runs = db.scalars(
            select(PipelineRun).where(
                PipelineRun.status.in_(NON_TERMINAL_RUN_STATUSES)
            )
        ).all()

        for run in stale_runs:
            # 2a. Abandoned new-ELT staged upload CSV & raw table.
            if run.is_new_source_upload == 1 and run.source_dataset_id:
                src_exists = db.get(Dataset, run.source_dataset_id) is not None
                if not src_exists:
                    try:
                        UUID(run.source_dataset_id)
                        csv_ref = f"{run.source_dataset_id}.csv"
                        safe_csv = validate_csv_cleanup_ref(csv_ref, upload_dir)
                        if safe_csv.exists():
                            safe_csv.unlink(missing_ok=True)
                            report.abandoned_upload_csvs_removed.append(csv_ref)
                    except Exception:
                        logger.warning(
                            "Failed removing abandoned upload CSV for run %s.",
                            run.id,
                            exc_info=True,
                        )
                    if (
                        run.intended_raw_table
                        and store.table_exists(conn, run.intended_raw_table)
                        and _safe_drop_table(conn, store, run.intended_raw_table)
                    ):
                        report.dropped_orphan_tables.append(run.intended_raw_table)
                    run.source_dataset_available = 0

            # 2b. Existing CSV source materialized to raw.* before crash.
            elif (
                run.is_new_source_upload == 0
                and run.intended_raw_table
                and run.source_dataset_id
            ):
                src_ds = db.get(Dataset, run.source_dataset_id)
                if (
                    src_ds is not None
                    and src_ds.storage_backend == "csv"
                    and store.table_exists(conn, run.intended_raw_table)
                    and _safe_drop_table(conn, store, run.intended_raw_table)
                ):
                    report.dropped_orphan_tables.append(run.intended_raw_table)

            # 2c. Output table vs Dataset row consistency.
            out_table = run.intended_output_table
            out_table_exists = False
            try:
                validate_table_ref(out_table)
                out_table_exists = store.table_exists(conn, out_table)
            except UnsafeIdentifierError:
                logger.critical(
                    "Invalid intended_output_table on run %s: %s",
                    run.id,
                    out_table,
                )

            out_ds = (
                db.get(Dataset, run.output_dataset_id)
                if run.output_dataset_id
                else None
            )

            if out_table_exists and out_ds is not None:
                logger.critical(
                    "Inconsistent state: run %s is non-terminal (%s) but "
                    "output dataset %s and table %s both exist; preserving dataset.",
                    run.id,
                    run.status,
                    out_ds.id,
                    out_table,
                )
                run.status = "failed"
                run.error_message = (
                    "inconsistent_state_dataset_exists_without_finalized_run"
                )
                run.output_dataset_available = 1
                report.inconsistent_runs.append(run.id)
            elif out_table_exists and out_ds is None:
                if _safe_drop_table(conn, store, out_table):
                    report.dropped_orphan_tables.append(out_table)
                run.status = "failed"
                run.error_message = "recovered_orphaned_output"
                run.output_dataset_available = 0
                report.reconciled_failed_runs.append(run.id)
            elif not out_table_exists and out_ds is not None:
                logger.critical(
                    "Broken dataset reference: run %s missing output table %s "
                    "referenced by dataset %s.",
                    run.id,
                    out_table,
                    out_ds.id,
                )
                out_ds.storage_status = "missing_table"
                run.status = "failed"
                run.error_message = "missing_output_table_on_restart"
                report.flagged_datasets[out_ds.id] = "missing_table"
                report.inconsistent_runs.append(run.id)
            else:
                run.status = "failed"
                run.error_message = "interrupted_on_restart"
                run.output_dataset_available = 0
                report.reconciled_failed_runs.append(run.id)

            run.finished_at = utc_now()

        db.commit()

        # 3. Drop all leftover processed._tmp_* tables.
        for table_ref in store.list_schema_tables(conn, "processed"):
            table_name = table_ref.split(".", 1)[1]
            if table_name.startswith("_tmp_") and _safe_drop_table(
                conn, store, table_ref
            ):
                report.dropped_temp_tables.append(table_ref)

        # 4. Retry committed pending_cleanups BEFORE orphan scan so known
        # deleted tables are cleared cleanly with their queue rows.
        done, failed = process_pending_cleanups(db, store, conn, upload_dir)
        report.cleanups_completed += done
        report.cleanups_failed += failed

        # 5. Bidirectional consistency scan (ALL datasets vs DuckDB & CSV).
        all_datasets = db.scalars(select(Dataset)).all()
        referenced_tables = {
            ds.duckdb_table for ds in all_datasets if ds.duckdb_table
        }

        # Direction A: DuckDB -> SQLite (drop unreferenced raw.ds_* / processed.ds_*).
        for schema_name in ("raw", "processed"):
            for table_ref in store.list_schema_tables(conn, schema_name):
                if table_ref not in referenced_tables:
                    table_name = table_ref.split(".", 1)[1]
                    if table_name.startswith("ds_") and _safe_drop_table(
                        conn, store, table_ref
                    ):
                        report.dropped_orphan_tables.append(table_ref)

        # Direction B: SQLite -> DuckDB / CSV invariants.
        all_duckdb_tables = {
            *store.list_schema_tables(conn, "raw"),
            *store.list_schema_tables(conn, "processed"),
        }
        for ds in all_datasets:
            status = classify_storage_state(
                ds,
                upload_dir=upload_dir,
                duckdb_tables=all_duckdb_tables,
            )
            if status != "ok":
                if ds.storage_status != status:
                    ds.storage_status = status
                report.flagged_datasets[ds.id] = status
                logger.critical(
                    "Storage invariant violation for dataset %s: status=%s.",
                    ds.id,
                    status,
                )
            elif ds.storage_status != "ok":
                ds.storage_status = "ok"

        db.commit()

    return report
