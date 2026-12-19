from __future__ import annotations

from collections.abc import Sequence

import pandas as pd

from app.etl.constants import RESERVED_ROW_ID_COLUMN
from app.etl.schemas import StepValidationReport, ValidationReport


class PipelineExecutionError(ValueError):
    """Raised on deterministic execution failures (no raw cell values)."""


class PipelineTimeoutError(TimeoutError):
    """Raised when a pipeline exceeds its execution deadline."""


def user_columns(columns: Sequence[str]) -> list[str]:
    return [col for col in columns if col != RESERVED_ROW_ID_COLUMN]


def count_nulls_df(df: pd.DataFrame) -> int:
    cols = user_columns(list(df.columns))
    if not cols:
        return 0
    return int(df[cols].isna().sum().sum())


def build_validation_report(
    *,
    rows_in: int,
    rows_out: int,
    nulls_before: int,
    nulls_after: int,
    step_reports: list[StepValidationReport],
) -> ValidationReport:
    return ValidationReport(
        rows_in=rows_in,
        rows_out=rows_out,
        rows_dropped=rows_in - rows_out,
        nulls_before=nulls_before,
        nulls_after=nulls_after,
        duplicates_removed=sum(s.duplicates_removed for s in step_reports),
        cast_errors_total=sum(s.cast_errors for s in step_reports),
        steps=step_reports,
    )
