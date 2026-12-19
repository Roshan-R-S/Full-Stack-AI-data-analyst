import logging
from pathlib import Path
from uuid import uuid4

import pandas as pd
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import UPLOAD_DIR
from app.models.conversation import Conversation
from app.models.dataset import Dataset
from app.models.saved_analysis import SavedAnalysis
from app.services.csv_cache import invalidate_cached_csv, load_cached_csv

logger = logging.getLogger(__name__)


def csv_path_for(
    dataset_id: str,
    upload_dir: Path | None = None,
) -> Path:
    directory = UPLOAD_DIR if upload_dir is None else upload_dir
    return directory / f"{dataset_id}.csv"


def read_dataset_df(
    dataset_id: str,
    *,
    upload_dir: Path | None = None,
) -> pd.DataFrame:
    """Public compatibility bridge for reading a stored dataset.

    Phase 0 supports legacy CSV-backed datasets (`storage_backend="csv"`).
    Later phases dispatch DuckDB-backed backends and strip `_row_id` here.
    """
    path = csv_path_for(dataset_id, upload_dir=upload_dir)

    try:
        return load_cached_csv(path)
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
        logger.exception(
            "Stored dataset read failed: %s", dataset_id
        )
        raise HTTPException(
            status_code=503,
            detail="Stored dataset could not be read.",
        ) from exc


def delete_dataset_artifacts(
    dataset: Dataset,
    db: Session,
    *,
    upload_dir: Path | None = None,
) -> None:
    """Stage CSV removal, delete metadata transactionally, then unlink.

    Phase 0 preserves exact v0.1.0 single-dataset CSV deletion behavior.
    Later phases extend this with recursive lineage closure, DuckDB table
    drops via `pending_cleanups`, and `missing_csv`/`unexpected_csv` rules.
    """
    dataset_id = dataset.id
    path = csv_path_for(dataset_id, upload_dir=upload_dir)
    staged_path = None

    # Move the CSV out of its active location first.
    # A failed rename leaves the database untouched.
    try:
        if path.exists():
            staged_path = path.with_name(
                f".{dataset_id}.{uuid4().hex}.deleting"
            )
            path.replace(staged_path)
    except OSError as exc:
        logger.exception(
            "Dataset delete staging failed: %s", dataset_id
        )
        raise HTTPException(
            status_code=503,
            detail="Could not prepare dataset deletion.",
        ) from exc

    try:
        conversations = db.scalars(
            select(Conversation).where(
                Conversation.dataset_id == dataset_id
            )
        ).all()

        for conversation in conversations:
            db.delete(conversation)

        saved_analyses = db.scalars(
            select(SavedAnalysis).where(
                SavedAnalysis.dataset_id == dataset_id
            )
        ).all()

        for item in saved_analyses:
            db.delete(item)

        db.delete(dataset)
        db.commit()

    except Exception as exc:
        db.rollback()

        # Restore the active CSV if SQLite could not commit.
        if staged_path is not None:
            try:
                staged_path.replace(path)
            except OSError as restore_exc:
                logger.exception(
                    "CRITICAL: Dataset file restoration "
                    "failed for %s; staged file: %s",
                    dataset_id,
                    staged_path,
                )
                raise HTTPException(
                    status_code=500,
                    detail=(
                        "Dataset deletion failed. "
                        "Manual file recovery may be required."
                    ),
                ) from restore_exc

        logger.exception(
            "Dataset database deletion failed: %s",
            dataset_id,
        )

        raise HTTPException(
            status_code=503,
            detail="Could not delete dataset. Please retry.",
        ) from exc

    # Once SQLite has committed, never restore the active CSV:
    # the metadata and dependent records are already deleted.
    if staged_path is not None:
        try:
            staged_path.unlink()
        except OSError:
            logger.warning(
                "Dataset %s was deleted, but staged file "
                "cleanup is pending: %s",
                dataset_id,
                staged_path,
                exc_info=True,
            )

    invalidate_cached_csv(path)
