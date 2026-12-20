from __future__ import annotations

import io
import math
import time
from collections.abc import Mapping, Sequence
from datetime import date, datetime

import pandas as pd

from app.core.config import MAX_COLUMNS, MAX_ROWS
from app.etl.constants import (
    BOOL_FALSE_LITERALS,
    BOOL_TRUE_LITERALS,
    FLOAT_STRING_PATTERN,
    INT64_MAX,
    INT64_MIN,
    INT_STRING_PATTERN,
    RESERVED_ROW_ID_COLUMN,
    normalize_float_str,
    parse_iso_date_literal,
    parse_iso_timestamp_literal,
    trim_whitespace,
)
from app.etl.csv_contract import validate_canonical_csv
from app.etl.quality import (
    PipelineExecutionError,
    PipelineTimeoutError,
    build_validation_report,
    count_nulls_df,
)
from app.etl.schemas import (
    CastTypeStep,
    DeduplicateStep,
    DropColumnsStep,
    DropNullsStep,
    FillNullsStep,
    FilterRowsStep,
    LogicalType,
    PipelineStep,
    RenameColumnsStep,
    StepValidationReport,
    StrictFilterSpec,
    TrimStringsStep,
    ValidationReport,
)
from app.etl.validator import validate_pipeline_steps

INT64_FLOAT_UPPER = 9223372036854775808.0  # 2**63 (exclusive upper bound)
INT64_FLOAT_LOWER = -9223372036854775808.0  # -2**63 (inclusive lower bound)


def load_canonical_csv_pandas(
    file_bytes: bytes,
    *,
    max_rows: int = MAX_ROWS,
    max_columns: int = MAX_COLUMNS,
) -> tuple[pd.DataFrame, dict[str, LogicalType]]:
    """Parse validated CSV bytes strictly as nullable StringDtype + _row_id."""
    meta = validate_canonical_csv(
        file_bytes,
        max_rows=max_rows,
        max_columns=max_columns,
    )

    df = pd.read_csv(
        io.BytesIO(file_bytes),
        engine="python",
        dtype="string",
        keep_default_na=False,
        na_filter=False,
        skip_blank_lines=False,
        sep=",",
        quotechar='"',
        doublequote=True,
        escapechar=None,
        encoding="utf-8-sig",
        on_bad_lines="error",
    )

    # Convert exact empty strings "" to pd.NA while preserving whitespace-only strings.
    for col in df.columns:
        series = df[col]
        df[col] = series.mask(series == "", pd.NA).astype("string")

    df.insert(0, RESERVED_ROW_ID_COLUMN, pd.RangeIndex(len(df), dtype="int64"))
    schema: dict[str, LogicalType] = {col: "string" for col in meta.columns}
    return df, schema


def _cast_scalar_to_int(val: object, source_type: LogicalType) -> int | None:
    if val is None or pd.isna(val):
        return None
    if source_type == "int":
        return int(val)
    if source_type == "bool":
        return 1 if bool(val) else 0
    if source_type == "float":
        fval = float(val)
        if (
            not math.isfinite(fval)
            or fval < INT64_FLOAT_LOWER
            or fval >= INT64_FLOAT_UPPER
            or math.floor(fval) != fval
        ):
            return None
        return int(fval)
    if source_type == "string":
        text = str(val)
        if not INT_STRING_PATTERN.fullmatch(text):
            return None
        parsed = int(trim_whitespace(text))
        if not (INT64_MIN <= parsed <= INT64_MAX):
            return None
        return parsed
    return None


def _cast_scalar_to_float(val: object, source_type: LogicalType) -> float | None:
    if val is None or pd.isna(val):
        return None
    if source_type == "float":
        fval = float(val)
        if not math.isfinite(fval):
            return None
        return 0.0 if fval == 0.0 else fval
    if source_type == "int":
        fval = float(int(val))
        return 0.0 if fval == 0.0 else fval
    if source_type == "bool":
        return 1.0 if bool(val) else 0.0
    if source_type == "string":
        text = str(val)
        if not FLOAT_STRING_PATTERN.fullmatch(text):
            return None
        fval = float(trim_whitespace(text))
        if not math.isfinite(fval):
            return None
        return 0.0 if fval == 0.0 else fval
    return None


def _cast_scalar_to_bool(val: object, source_type: LogicalType) -> bool | None:
    if val is None or pd.isna(val):
        return None
    if source_type == "bool":
        return bool(val)
    if source_type == "int":
        ival = int(val)
        if ival == 1:
            return True
        if ival == 0:
            return False
        return None
    if source_type == "float":
        fval = float(val)
        if not math.isfinite(fval):
            return None
        if fval == 1.0:
            return True
        if fval == 0.0:
            return False
        return None
    if source_type == "string":
        lowered = trim_whitespace(str(val)).lower()
        if lowered in BOOL_TRUE_LITERALS:
            return True
        if lowered in BOOL_FALSE_LITERALS:
            return False
        return None
    return None


def _cast_scalar_to_date(val: object, source_type: LogicalType) -> date | None:
    if val is None or pd.isna(val):
        return None
    if source_type == "date":
        return val.date() if isinstance(val, datetime) else val
    if source_type == "timestamp":
        return val.to_pydatetime().date() if hasattr(val, "to_pydatetime") else val.date()
    if source_type == "string":
        try:
            return parse_iso_date_literal(str(val))
        except ValueError:
            return None
    return None


def _cast_scalar_to_timestamp(
    val: object, source_type: LogicalType
) -> datetime | None:
    if val is None or pd.isna(val):
        return None
    if source_type == "timestamp":
        return val.to_pydatetime() if hasattr(val, "to_pydatetime") else val
    if source_type == "date":
        dval = val.date() if isinstance(val, datetime) else val
        return datetime(dval.year, dval.month, dval.day, 0, 0, 0)
    if source_type == "string":
        try:
            return parse_iso_timestamp_literal(str(val))
        except ValueError:
            return None
    return None


def _cast_scalar_to_string(val: object, source_type: LogicalType) -> str | None:
    if val is None or pd.isna(val):
        return None
    if source_type == "string":
        return str(val)
    if source_type == "bool":
        return "true" if bool(val) else "false"
    if source_type == "int":
        return str(int(val))
    if source_type == "float":
        return normalize_float_str(float(val))
    if source_type == "date":
        dval = val.date() if isinstance(val, datetime) else val
        return dval.strftime("%Y-%m-%d")
    if source_type == "timestamp":
        dt = val.to_pydatetime() if hasattr(val, "to_pydatetime") else val
        if dt.microsecond == 0:
            return dt.strftime("%Y-%m-%dT%H:%M:%S")
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")
    return str(val)


def _apply_cast_series(
    series: pd.Series,
    source_type: LogicalType,
    target_type: LogicalType,
) -> tuple[pd.Series, int]:
    if source_type == target_type and target_type != "float":
        return series.copy(), 0

    converter = {
        "int": _cast_scalar_to_int,
        "float": _cast_scalar_to_float,
        "bool": _cast_scalar_to_bool,
        "date": _cast_scalar_to_date,
        "timestamp": _cast_scalar_to_timestamp,
        "string": _cast_scalar_to_string,
    }[target_type]

    results: list[object] = []
    cast_errors = 0

    for val in series.tolist():
        was_null = val is None or pd.isna(val)
        converted = converter(val, source_type)
        if not was_null and converted is None:
            cast_errors += 1
        results.append(converted)

    if target_type == "int":
        return pd.Series(results, index=series.index, dtype="Int64"), cast_errors
    if target_type == "float":
        float_vals = [float("nan") if r is None else r for r in results]
        return pd.Series(float_vals, index=series.index, dtype="float64"), cast_errors
    if target_type == "bool":
        return pd.Series(results, index=series.index, dtype="boolean"), cast_errors
    if target_type == "date":
        return pd.Series(results, index=series.index, dtype=object), cast_errors
    if target_type == "timestamp":
        return pd.Series(results, index=series.index, dtype="datetime64[us]"), cast_errors
    return pd.Series(results, index=series.index, dtype="string"), cast_errors


def _filter_mask(
    series: pd.Series,
    col_type: LogicalType,
    spec: StrictFilterSpec,
) -> pd.Series:
    op = spec.operator
    value = spec.value
    non_null = ~pd.isna(series)

    if op == "contains":
        assert isinstance(value, str)
        needle = value.lower()
        return pd.Series(
            [
                False if pd.isna(v) else needle in str(v).lower()
                for v in series.tolist()
            ],
            index=series.index,
            dtype=bool,
        )

    def _normalize_target(item):
        if col_type == "date":
            return parse_iso_date_literal(item)
        if col_type == "timestamp":
            return parse_iso_timestamp_literal(item)
        if col_type in {"int", "float"}:
            return float(item)
        return item

    def _normalize_cell(cell):
        if col_type == "date":
            return cell.date() if isinstance(cell, datetime) else cell
        if col_type == "timestamp":
            return cell.to_pydatetime() if hasattr(cell, "to_pydatetime") else cell
        if col_type in {"int", "float"}:
            return float(cell)
        if col_type == "bool":
            return bool(cell)
        return str(cell)

    if op == "in":
        assert isinstance(value, list)
        targets = {_normalize_target(item) for item in value}
        mask = [
            False if not ok else (_normalize_cell(cell) in targets)
            for ok, cell in zip(non_null.tolist(), series.tolist(), strict=True)
        ]
        return pd.Series(mask, index=series.index, dtype=bool)

    target = _normalize_target(value)
    out: list[bool] = []
    for ok, cell in zip(non_null.tolist(), series.tolist(), strict=True):
        if not ok:
            out.append(False)
            continue
        left = _normalize_cell(cell)
        if op == "eq":
            out.append(left == target)
        elif op == "ne":
            out.append(left != target)
        elif op == "gt":
            out.append(left > target)
        elif op == "gte":
            out.append(left >= target)
        elif op == "lt":
            out.append(left < target)
        elif op == "lte":
            out.append(left <= target)
        else:
            raise PipelineExecutionError(f"Unsupported filter operator: {op}")
    return pd.Series(out, index=series.index, dtype=bool)


def execute_steps_pandas(
    df: pd.DataFrame,
    initial_schema: Mapping[str, LogicalType],
    steps: Sequence[PipelineStep],
    *,
    allow_empty: bool = False,
    deadline: float | None = None,
) -> tuple[pd.DataFrame, dict[str, LogicalType], ValidationReport]:
    """Execute validated PipelineSteps in memory using Pandas (ETL runner)."""
    if RESERVED_ROW_ID_COLUMN not in df.columns:
        raise ValueError("Input DataFrame must contain internal '_row_id' column.")

    validate_pipeline_steps(initial_schema, steps)

    current = df.copy(deep=True)
    current = current.sort_values(RESERVED_ROW_ID_COLUMN, kind="stable").reset_index(drop=True)
    schema: dict[str, LogicalType] = dict(initial_schema)

    rows_initial = len(current)
    nulls_before = count_nulls_df(current)
    step_reports: list[StepValidationReport] = []

    for index, step in enumerate(steps):
        if deadline is not None and time.monotonic() > deadline:
            raise PipelineTimeoutError("Pipeline execution timed out.")

        prev = current
        step_rows_in = len(prev)
        nulls_filled = 0
        duplicates_removed = 0
        cast_errors = 0
        warnings: list[str] = []

        if isinstance(step, TrimStringsStep):
            current = prev.copy()
            for col in step.columns:
                out_vals: list[str | None] = []
                for val in current[col].tolist():
                    if val is None or pd.isna(val):
                        out_vals.append(None)
                        continue
                    cleaned = trim_whitespace(str(val))
                    if step.case == "lower":
                        cleaned = cleaned.lower()
                    elif step.case == "upper":
                        cleaned = cleaned.upper()
                    out_vals.append(cleaned)
                current[col] = pd.Series(out_vals, index=current.index, dtype="string")

        elif isinstance(step, DropNullsStep):
            current = (
                prev.dropna(subset=step.columns, how=step.how)
                .sort_values(RESERVED_ROW_ID_COLUMN, kind="stable")
                .reset_index(drop=True)
            )

        elif isinstance(step, FillNullsStep):
            current = prev.copy()
            col_type = schema[step.column]
            mask = pd.isna(current[step.column])
            nulls_filled = int(mask.sum())
            if col_type == "float":
                fill_val = float(step.value)
                current[step.column] = current[step.column].fillna(fill_val).astype("float64")
            elif col_type == "int":
                current[step.column] = current[step.column].fillna(int(step.value)).astype("Int64")
            elif col_type == "bool":
                current[step.column] = current[step.column].fillna(bool(step.value)).astype("boolean")
            else:
                current[step.column] = current[step.column].fillna(str(step.value)).astype("string")

        elif isinstance(step, DeduplicateStep):
            subset = list(schema.keys()) if step.subset is None else step.subset
            # prev is already sorted by _row_id ASC -> keep='first' keeps min, 'last' keeps max.
            deduped = prev.drop_duplicates(subset=subset, keep=step.keep)
            current = deduped.sort_values(RESERVED_ROW_ID_COLUMN, kind="stable").reset_index(drop=True)
            duplicates_removed = step_rows_in - len(current)

        elif isinstance(step, CastTypeStep):
            current = prev.copy()
            src_type = schema[step.column]
            converted, cast_errors = _apply_cast_series(
                current[step.column],
                src_type,
                step.target_type,
            )
            if cast_errors > 0 and step.on_error == "fail":
                raise PipelineExecutionError(
                    f"Step {index}: {cast_errors} value(s) failed cast to "
                    f"{step.target_type} in column '{step.column}'."
                )
            if cast_errors > 0:
                warnings.append(
                    f"{cast_errors} invalid value(s) coerced to NULL "
                    f"in column '{step.column}'"
                )
            current[step.column] = converted
            schema[step.column] = step.target_type

        elif isinstance(step, RenameColumnsStep):
            current = prev.rename(columns=step.mapping)
            schema = {
                step.mapping.get(name, name): dtype
                for name, dtype in schema.items()
            }

        elif isinstance(step, DropColumnsStep):
            current = prev.drop(columns=step.columns)
            to_drop = set(step.columns)
            schema = {
                name: dtype
                for name, dtype in schema.items()
                if name not in to_drop
            }

        elif isinstance(step, FilterRowsStep):
            col_type = schema[step.filter.column]
            mask = _filter_mask(prev[step.filter.column], col_type, step.filter)
            current = (
                prev.loc[mask]
                .sort_values(RESERVED_ROW_ID_COLUMN, kind="stable")
                .reset_index(drop=True)
            )

        else:
            raise PipelineExecutionError(f"Step {index}: unsupported step type.")

        # Best-effort release of prior intermediate frame.
        del prev

        step_rows_out = len(current)
        step_reports.append(
            StepValidationReport(
                index=index,
                step_type=step.step_type,
                rows_in=step_rows_in,
                rows_out=step_rows_out,
                nulls_filled=nulls_filled,
                duplicates_removed=duplicates_removed,
                cast_errors=cast_errors,
                warnings=warnings,
            )
        )

        if step_rows_out == 0 and not allow_empty:
            raise PipelineExecutionError("Pipeline produced 0 rows.")

    rows_out = len(current)
    if rows_out == 0 and not allow_empty:
        raise PipelineExecutionError("Pipeline produced 0 rows.")

    report = build_validation_report(
        rows_in=rows_initial,
        rows_out=rows_out,
        nulls_before=nulls_before,
        nulls_after=count_nulls_df(current),
        step_reports=step_reports,
    )
    return current, schema, report
