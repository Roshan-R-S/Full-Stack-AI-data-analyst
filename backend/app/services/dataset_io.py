from __future__ import annotations

import logging
from pathlib import Path
from uuid import uuid4

import pandas as pd
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import DUCKDB_LOCK_TIMEOUT_SEC, UPLOAD_DIR
from app.etl.arrow_io import duckdb_table_to_pandas
from app.etl.duckdb_store import (
    DuckDBStore,
    StorageBusyError,
    StorageShuttingDownError,
    get_duckdb_store,
)
from app.etl.pandas_runner import load_canonical_csv_pandas
from app.etl.recovery import process_pending_cleanups
from app.etl.schemas import LogicalType
from app.etl.service import get_dependent_counts, get_descendant_closure
from app.etl.sql_safety import UnsafeIdentifierError, validate_table_ref
from app.models.conversation import Conversation
from app.models.dataset import Dataset
from app.models.pending_cleanup import PendingCleanup
from app.models.pipeline import Pipeline
from app.models.pipeline_run import PipelineRun
from app.models.saved_analysis import SavedAnalysis
from app.services.csv_cache import invalidate_cached_csv, load_cached_csv

logger = logging.getLogger(__name__)


def csv_path_for(
    dataset_id: str,
    upload_dir: Path | None = None,
) -> Path:
    directory = UPLOAD_DIR if upload_dir is None else upload_dir
    return directory / f"{dataset_id}.csv"


def _storage_busy_http_error(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "detail": "Another DuckDB operation is in progress. Please retry.",
            "code": "storage_busy",
        },
        headers={"Retry-After": "2"},
    )


def _read_with_dispatch(
    dataset_id: str,
    db: Session,
    *,
    include_row_id: bool,
    canonical_csv_for_raw: bool,
    upload_dir: Path | None = None,
    store: DuckDBStore | None = None,
) -> tuple[pd.DataFrame, dict[str, LogicalType] | None]:
    active_store = get_duckdb_store() if store is None else store

    try:
        with active_store.read_session(timeout=DUCKDB_LOCK_TIMEOUT_SEC) as conn:
            # Lock-first metadata revalidation (prevents stale ORM read vs delete race).
            db.expire_all()
            dataset = db.get(Dataset, dataset_id)
            if dataset is None:
                raise HTTPException(
                    status_code=404,
                    detail="Dataset not found.",
                )
            if dataset.storage_status != "ok":
                raise HTTPException(
                    status_code=500,
                    detail=f"Stored dataset is unavailable ({dataset.storage_status}).",
                )

            if dataset.storage_backend == "csv":
                path = csv_path_for(dataset_id, upload_dir=upload_dir)
                try:
                    if canonical_csv_for_raw:
                        return load_canonical_csv_pandas(path.read_bytes())
                    return load_cached_csv(path), None
                except FileNotFoundError as exc:
                    raise HTTPException(
                        status_code=500,
                        detail="Stored dataset file is missing.",
                    ) from exc
                except ValueError as exc:
                    raise HTTPException(
                        status_code=422,
                        detail="Stored CSV is invalid.",
                    ) from exc
                except OSError as exc:
                    logger.exception("Stored dataset read failed: %s", dataset_id)
                    raise HTTPException(
                        status_code=503,
                        detail="Stored dataset could not be read.",
                    ) from exc

            if dataset.storage_backend in {"csv+duckdb", "duckdb"}:
                if not dataset.duckdb_table:
                    raise HTTPException(
                        status_code=500,
                        detail="Stored dataset table reference is missing.",
                    )
                try:
                    validate_table_ref(dataset.duckdb_table)
                    if not active_store.table_exists(conn, dataset.duckdb_table):
                        raise HTTPException(
                            status_code=500,
                            detail="Stored dataset table is missing.",
                        )
                    return duckdb_table_to_pandas(
                        conn,
                        dataset.duckdb_table,
                        include_row_id=include_row_id,
                    )
                except UnsafeIdentifierError as exc:
                    raise HTTPException(
                        status_code=500,
                        detail="Stored dataset table reference is invalid.",
                    ) from exc

            raise HTTPException(
                status_code=500,
                detail="Stored dataset backend is invalid.",
            )

    except StorageBusyError as exc:
        raise _storage_busy_http_error(exc) from exc
    except StorageShuttingDownError as exc:
        raise HTTPException(
            status_code=503,
            detail="Server is shutting down.",
        ) from exc


def read_dataset_df(
    dataset_id: str,
    db: Session,
    *,
    upload_dir: Path | None = None,
    store: DuckDBStore | None = None,
) -> pd.DataFrame:
    """Public compatibility bridge: always strips internal _row_id."""
    df, _ = _read_with_dispatch(
        dataset_id,
        db,
        include_row_id=False,
        canonical_csv_for_raw=False,
        upload_dir=upload_dir,
        store=store,
    )
    return df


def read_pipeline_input_df(
    dataset_id: str,
    db: Session,
    *,
    upload_dir: Path | None = None,
    store: DuckDBStore | None = None,
) -> tuple[pd.DataFrame, dict[str, LogicalType]]:
    """Internal pipeline reader: preserves hidden _row_id and canonical types."""
    df, schema = _read_with_dispatch(
        dataset_id,
        db,
        include_row_id=True,
        canonical_csv_for_raw=True,
        upload_dir=upload_dir,
        store=store,
    )
    assert schema is not None
    return df, schema


def delete_dataset_artifacts(
    dataset_id: str,
    db: Session,
    *,
    cascade: bool = False,
    upload_dir: Path | None = None,
    store: DuckDBStore | None = None,
) -> None:
    """Delete a dataset (and optionally recursive descendants) safely.

    Follows the exact 7-step frozen sequence: NEVER drops DuckDB tables before
    the SQLite deletion transaction commits.
    """
    active_store = get_duckdb_store() if store is None else store
    directory = UPLOAD_DIR if upload_dir is None else upload_dir

    try:
        with active_store.write_session(timeout=DUCKDB_LOCK_TIMEOUT_SEC) as conn:
            # 1. Re-fetch root dataset under exclusive lock.
            db.expire_all()
            root = db.get(Dataset, dataset_id)
            if root is None:
                raise HTTPException(
                    status_code=404,
                    detail="Dataset not found.",
                )

            # 2. Compute recursive descendant closure (leaves-first).
            descendants = get_descendant_closure(db, dataset_id)
            if descendants and not cascade:
                dep_ids = [d.id for d, _ in descendants]
                raise HTTPException(
                    status_code=409,
                    detail={
                        "detail": (
                            "Dataset has dependent processed datasets. "
                            "Pass cascade=true to delete them."
                        ),
                        "code": "has_dependents",
                        "dependents": [
                            {
                                "id": d.id,
                                "filename": d.filename,
                                "layer": d.layer,
                                "depth": depth,
                            }
                            for d, depth in descendants
                        ],
                        "dependent_counts": get_dependent_counts(db, dep_ids),
                    },
                )

            closure: list[Dataset] = [d for d, _ in descendants] + [root]
            closure_ids = [d.id for d in closure]

            # Guard untrusted / invalid storage states BEFORE staging or SQLite tx.
            repair_ids = [
                d.id
                for d in closure
                if d.storage_status in {"invalid_table_ref", "invalid_storage_state"}
            ]
            if repair_ids:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "detail": (
                            "Dataset storage state requires repair before deletion."
                        ),
                        "code": "repair_required",
                        "dataset_ids": repair_ids,
                    },
                )

            # 3. Stage canonical CSV files for csv / csv+duckdb datasets only.
            staged_files: list[tuple[Path, Path, str]] = []  # (orig, staged, ds_id)
            cache_paths_to_invalidate: list[Path] = []

            try:
                for ds in closure:
                    path = csv_path_for(ds.id, upload_dir=directory)
                    cache_paths_to_invalidate.append(path)

                    if ds.layer == "processed" and ds.storage_backend == "duckdb":
                        # unexpected_csv: preserve untouched and log CRITICAL.
                        if path.exists() or ds.storage_status == "unexpected_csv":
                            logger.critical(
                                "Dataset %s has storage_status=unexpected_csv; "
                                "leaving unexpected file untouched during deletion.",
                                ds.id,
                            )
                        continue

                    if ds.storage_backend in {"csv", "csv+duckdb"}:
                        if not path.exists():
                            if ds.storage_status != "missing_csv":
                                logger.warning(
                                    "Expected CSV missing during delete of dataset %s; "
                                    "treating as already absent.",
                                    ds.id,
                                )
                            continue
                        staged_path = path.with_name(
                            f".{ds.id}.{uuid4().hex}.deleting"
                        )
                        path.replace(staged_path)
                        staged_files.append((path, staged_path, ds.id))
            except OSError as exc:
                # Reverse-rename any already-staged CSVs.
                for orig_path, staged_path, ds_id in reversed(staged_files):
                    try:
                        if staged_path.exists():
                            staged_path.replace(orig_path)
                    except OSError:
                        logger.critical(
                            "CRITICAL: Reverse-rename failed for dataset %s (%s).",
                            ds_id,
                            staged_path,
                            exc_info=True,
                        )
                logger.exception("Dataset delete staging failed for %s.", dataset_id)
                raise HTTPException(
                    status_code=503,
                    detail="Could not prepare dataset deletion.",
                ) from exc

            # 4. SINGLE SQLite transaction (leaves-first, NEVER drop DuckDB first).
            try:
                conversations = db.scalars(
                    select(Conversation).where(
                        Conversation.dataset_id.in_(closure_ids)
                    )
                ).all()
                for conv in conversations:
                    db.delete(conv)

                saved_analyses = db.scalars(
                    select(SavedAnalysis).where(
                        SavedAnalysis.dataset_id.in_(closure_ids)
                    )
                ).all()
                for item in saved_analyses:
                    db.delete(item)

                # Preserve reusable pipeline templates; clear deleted source ref.
                db.execute(
                    update(Pipeline)
                    .where(Pipeline.source_dataset_id.in_(closure_ids))
                    .values(source_dataset_id=None)
                )

                # Preserve pipeline_runs audit history; mark availability flags false.
                db.execute(
                    update(PipelineRun)
                    .where(PipelineRun.source_dataset_id.in_(closure_ids))
                    .values(source_dataset_available=0)
                )
                db.execute(
                    update(PipelineRun)
                    .where(PipelineRun.output_dataset_id.in_(closure_ids))
                    .values(output_dataset_available=0)
                )

                # Enqueue cleanup rows for every valid DuckDB table and staged CSV.
                for ds in closure:
                    if ds.duckdb_table:
                        db.add(
                            PendingCleanup(
                                id=str(uuid4()),
                                target_type="duckdb_table",
                                target_ref=ds.duckdb_table,
                                reason="dataset_delete",
                            )
                        )
                for _orig, staged_path, _ds_id in staged_files:
                    db.add(
                        PendingCleanup(
                            id=str(uuid4()),
                            target_type="csv_file",
                            target_ref=staged_path.name,
                            reason="dataset_delete",
                        )
                    )

                # Delete datasets leaves-first (satisfies ON DELETE RESTRICT FK).
                for ds in closure:
                    db.delete(ds)
                    db.flush()

                db.commit()

            except Exception as exc:
                db.rollback()
                # Restore staged CSVs; DuckDB tables were never touched.
                restore_failed = False
                for orig_path, staged_path, ds_id in reversed(staged_files):
                    try:
                        if staged_path.exists():
                            staged_path.replace(orig_path)
                    except OSError:
                        restore_failed = True
                        logger.critical(
                            "CRITICAL: Dataset file restoration failed for %s; "
                            "staged file: %s",
                            ds_id,
                            staged_path,
                            exc_info=True,
                        )
                if restore_failed:
                    raise HTTPException(
                        status_code=500,
                        detail=(
                            "Dataset deletion failed. "
                            "Manual file recovery may be required."
                        ),
                    ) from exc

                logger.exception(
                    "Dataset database deletion failed for %s.", dataset_id
                )
                raise HTTPException(
                    status_code=503,
                    detail="Could not delete dataset. Please retry.",
                ) from exc

            # 5. Process committed pending_cleanups (drop DuckDB tables + unlink CSVs).
            process_pending_cleanups(db, active_store, conn, directory)

            for p in cache_paths_to_invalidate:
                invalidate_cached_csv(p)

    except StorageBusyError as exc:
        raise _storage_busy_http_error(exc) from exc
    except StorageShuttingDownError as exc:
        raise HTTPException(
            status_code=503,
            detail="Server is shutting down.",
        ) from exc
