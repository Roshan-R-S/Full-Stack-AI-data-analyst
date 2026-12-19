from __future__ import annotations

import csv
import io
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from app.core.config import MAX_COLUMNS, MAX_ROWS
from app.etl.constants import (
    BOOL_FALSE_LITERALS,
    BOOL_TRUE_LITERALS,
    INT64_MAX,
    INT64_MIN,
    RESERVED_ROW_ID_COLUMN,
    parse_iso_date_literal,
    parse_iso_timestamp_literal,
)
from app.etl.csv_contract import validate_canonical_csv
from app.etl.quality import (
    PipelineExecutionError,
    PipelineTimeoutError,
    build_validation_report,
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
from app.etl.sql_safety import (
    build_duckdb_columns_literal,
    quote_identifier,
    quote_table_ref,
    sql_string_literal,
)
from app.etl.validator import validate_pipeline_steps

if TYPE_CHECKING:
    import duckdb

# DuckDB RE2 syntax uses \x{...} for Unicode code points.
_RE2_WS_CLASS = (
    r"[\x{0020}\x{0009}\x{000a}\x{000d}\x{000b}\x{000c}"
    r"\x{00a0}\x{1680}\x{2000}-\x{200a}"
    r"\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}]"
)
_RE2_TRIM_PATTERN = f"^{_RE2_WS_CLASS}+|{_RE2_WS_CLASS}+$"
_RE2_INT_PATTERN = f"^{_RE2_WS_CLASS}*[+-]?[0-9]+{_RE2_WS_CLASS}*$"
_RE2_FLOAT_PATTERN = (
    f"^{_RE2_WS_CLASS}*"
    r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
    f"{_RE2_WS_CLASS}*$"
)
_RE2_DATE_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
_RE2_TIMESTAMP_PATTERN = (
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"[T ]"
    r"[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?$"
)


def _write_ordinal_csv(file_bytes: bytes, dest_path: Path) -> tuple[str, ...]:
    """Write a temporary CSV with explicit logical _row_id from csv.reader order.

    DuckDB 1.5.6 read_csv does not expose file_row_number. Assigning the
    ordinal during strict csv.reader parsing guarantees deterministic logical
    record identity across multiline quoted fields, BOM, and mixed line endings
    without ever using unordered row_number() OVER ().
    """
    text = file_bytes.decode("utf-8-sig")
    reader = csv.reader(
        io.StringIO(text, newline=""),
        delimiter=",",
        quotechar='"',
        doublequote=True,
        escapechar=None,
        strict=True,
    )
    header = next(reader)

    with dest_path.open("w", encoding="utf-8", newline="") as out_file:
        writer = csv.writer(
            out_file,
            delimiter=",",
            quotechar='"',
            doublequote=True,
            lineterminator="\n",
        )
        writer.writerow([RESERVED_ROW_ID_COLUMN, *header])
        for row_id, row in enumerate(reader):
            writer.writerow([str(row_id), *row])

    return tuple(header)


def load_canonical_csv_duckdb(
    conn: duckdb.DuckDBPyConnection,
    csv_path: Path,
    target_table_ref: str,
    *,
    max_rows: int = MAX_ROWS,
    max_columns: int = MAX_COLUMNS,
) -> tuple[tuple[str, ...], dict[str, LogicalType]]:
    """Validate and load a canonical CSV directly into DuckDB with explicit _row_id."""
    file_bytes = csv_path.read_bytes()
    meta = validate_canonical_csv(
        file_bytes,
        max_rows=max_rows,
        max_columns=max_columns,
    )

    quoted_target = quote_table_ref(target_table_ref)
    cols_map = build_duckdb_columns_literal(meta.columns)
    cols_with_id = "{'_row_id': 'BIGINT', " + cols_map[1:]
    select_cols = ", ".join(
        [quote_identifier(RESERVED_ROW_ID_COLUMN)]
        + [quote_identifier(c) for c in meta.columns]
    )

    with tempfile.TemporaryDirectory(prefix="duckdb_ord_") as tmp_dir:
        ord_path = Path(tmp_dir) / "input.csv"
        _write_ordinal_csv(file_bytes, ord_path)
        escaped_path = sql_string_literal(ord_path.as_posix())
        conn.execute(
            f"CREATE OR REPLACE TABLE {quoted_target} AS "
            f"SELECT {select_cols} "
            f"FROM read_csv({escaped_path}, "
            "all_varchar=false, header=true, delim=',', quote='\"', "
            "escape='\"', strict_mode=true, nullstr='', "
            "allow_quoted_nulls=true, ignore_errors=false, "
            f"auto_detect=false, parallel=false, columns={cols_with_id}) "
            f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC"
        )

    schema: dict[str, LogicalType] = {col: "string" for col in meta.columns}
    return meta.columns, schema


def _count_nulls_duckdb(
    conn: duckdb.DuckDBPyConnection,
    quoted_table: str,
    columns: Sequence[str],
) -> int:
    if not columns:
        return 0
    terms = " + ".join(
        f"SUM(CASE WHEN {quote_identifier(c)} IS NULL THEN 1 ELSE 0 END)"
        for c in columns
    )
    row = conn.execute(f"SELECT COALESCE({terms}, 0) FROM {quoted_table}").fetchone()
    return int(row[0]) if row else 0


def _count_rows_duckdb(conn: duckdb.DuckDBPyConnection, quoted_table: str) -> int:
    row = conn.execute(f"SELECT COUNT(*) FROM {quoted_table}").fetchone()
    return int(row[0]) if row else 0


def _trim_expr(col_sql: str, case: str) -> tuple[str, list]:
    expr = f"regexp_replace({col_sql}, ?, '', 'g')"
    if case == "lower":
        expr = f"lower({expr})"
    elif case == "upper":
        expr = f"upper({expr})"
    return expr, [_RE2_TRIM_PATTERN]


def _cast_expr_sql(
    col_sql: str,
    source_type: LogicalType,
    target_type: LogicalType,
) -> tuple[str, list]:
    params: list = []

    if source_type == target_type and target_type != "float":
        return col_sql, params

    if target_type == "int":
        if source_type == "bool":
            return f"CASE WHEN {col_sql} IS NULL THEN NULL WHEN {col_sql} THEN 1::BIGINT ELSE 0::BIGINT END", []
        if source_type == "float":
            return (
                (f"CASE WHEN {col_sql} IS NULL OR NOT isfinite({col_sql}) "
                f"OR {col_sql} < -9223372036854775808.0 "
                f"OR {col_sql} >= 9223372036854775808.0 "
                f"OR floor({col_sql}) != {col_sql} "
                f"THEN NULL ELSE CAST({col_sql} AS BIGINT) END"),
                [],
            )
        if source_type == "string":
            return (
                (f"CASE WHEN {col_sql} IS NULL OR NOT regexp_full_match({col_sql}, ?) "
                f"THEN NULL ELSE TRY_CAST(regexp_replace({col_sql}, ?, '', 'g') AS BIGINT) END"),
                [_RE2_INT_PATTERN, _RE2_TRIM_PATTERN],
            )

    if target_type == "float":
        if source_type == "float":
            return (
                (f"CASE WHEN {col_sql} IS NULL OR NOT isfinite({col_sql}) THEN NULL "
                f"WHEN {col_sql} = 0.0 THEN 0.0::DOUBLE ELSE {col_sql}::DOUBLE END"),
                [],
            )
        if source_type == "int":
            return (
                (f"CASE WHEN {col_sql} IS NULL THEN NULL "
                f"WHEN {col_sql} = 0 THEN 0.0::DOUBLE ELSE CAST({col_sql} AS DOUBLE) END"),
                [],
            )
        if source_type == "bool":
            return (
                (f"CASE WHEN {col_sql} IS NULL THEN NULL "
                f"WHEN {col_sql} THEN 1.0::DOUBLE ELSE 0.0::DOUBLE END"),
                [],
            )
        if source_type == "string":
            trimmed = f"regexp_replace({col_sql}, ?, '', 'g')"
            parsed = f"TRY_CAST({trimmed} AS DOUBLE)"
            return (
                (f"CASE WHEN {col_sql} IS NULL OR NOT regexp_full_match({col_sql}, ?) "
                f"THEN NULL "
                f"WHEN {parsed} IS NULL OR NOT isfinite({parsed}) THEN NULL "
                f"WHEN {parsed} = 0.0 THEN 0.0::DOUBLE "
                f"ELSE {parsed} END"),
                [_RE2_FLOAT_PATTERN, _RE2_TRIM_PATTERN, _RE2_TRIM_PATTERN, _RE2_TRIM_PATTERN, _RE2_TRIM_PATTERN],
            )

    if target_type == "bool":
        if source_type == "int":
            return (
                (f"CASE WHEN {col_sql} = 1 THEN TRUE "
                f"WHEN {col_sql} = 0 THEN FALSE ELSE NULL END"),
                [],
            )
        if source_type == "float":
            return (
                (f"CASE WHEN {col_sql} IS NULL OR NOT isfinite({col_sql}) THEN NULL "
                f"WHEN {col_sql} = 1.0 THEN TRUE "
                f"WHEN {col_sql} = 0.0 THEN FALSE ELSE NULL END"),
                [],
            )
        if source_type == "string":
            lowered = f"lower(regexp_replace({col_sql}, ?, '', 'g'))"
            true_list = sorted(BOOL_TRUE_LITERALS)
            false_list = sorted(BOOL_FALSE_LITERALS)
            true_ph = ", ".join("?" for _ in true_list)
            false_ph = ", ".join("?" for _ in false_list)
            return (
                (f"CASE WHEN {col_sql} IS NULL THEN NULL "
                f"WHEN {lowered} IN ({true_ph}) THEN TRUE "
                f"WHEN {lowered} IN ({false_ph}) THEN FALSE "
                f"ELSE NULL END"),
                [_RE2_TRIM_PATTERN, *true_list, _RE2_TRIM_PATTERN, *false_list],
            )

    if target_type == "date":
        if source_type == "timestamp":
            return f"CAST({col_sql} AS DATE)", []
        if source_type == "string":
            trimmed = f"regexp_replace({col_sql}, ?, '', 'g')"
            return (
                (f"CASE WHEN {col_sql} IS NULL OR NOT regexp_full_match({trimmed}, ?) "
                f"THEN NULL ELSE TRY_CAST({trimmed} AS DATE) END"),
                [_RE2_TRIM_PATTERN, _RE2_DATE_PATTERN, _RE2_TRIM_PATTERN],
            )

    if target_type == "timestamp":
        if source_type == "date":
            return f"CAST({col_sql} AS TIMESTAMP)", []
        if source_type == "string":
            trimmed = f"regexp_replace({col_sql}, ?, '', 'g')"
            # Append 'Z' when naive so naive timestamps are strictly UTC.
            has_tz = r"(?:Z|[+-][0-9]{2}:[0-9]{2})$"
            as_utc = (
                f"CASE WHEN regexp_matches({trimmed}, ?) "
                f"THEN TRY_CAST({trimmed} AS TIMESTAMPTZ) "
                f"ELSE TRY_CAST({trimmed} || 'Z' AS TIMESTAMPTZ) END"
            )
            return (
                (f"CASE WHEN {col_sql} IS NULL OR NOT regexp_full_match({trimmed}, ?) "
                f"THEN NULL ELSE ({as_utc}) AT TIME ZONE 'UTC' END"),
                [
                    _RE2_TRIM_PATTERN,
                    _RE2_TIMESTAMP_PATTERN,
                    _RE2_TRIM_PATTERN,
                    has_tz,
                    _RE2_TRIM_PATTERN,
                    _RE2_TRIM_PATTERN,
                ],
            )

    if target_type == "string":
        if source_type == "bool":
            return (
                (f"CASE WHEN {col_sql} IS NULL THEN NULL "
                f"WHEN {col_sql} THEN 'true' ELSE 'false' END"),
                [],
            )
        if source_type == "int":
            return f"CAST({col_sql} AS VARCHAR)", []
        if source_type == "date":
            return f"strftime({col_sql}, '%Y-%m-%d')", []
        if source_type == "timestamp":
            return (
                (f"CASE WHEN {col_sql} IS NULL THEN NULL "
                f"WHEN extract('microsecond' FROM {col_sql}) % 1000000 = 0 "
                f"THEN strftime({col_sql}, '%Y-%m-%dT%H:%M:%S') "
                f"ELSE strftime({col_sql}, '%Y-%m-%dT%H:%M:%S.%f') END"),
                [],
            )
        if source_type == "float":
            raw_fmt = f"printf('%.15g', {col_sql})"
            exp_norm = (
                f"CASE WHEN regexp_matches({raw_fmt}, '^(.+)[eE]([+-]?)([0-9]+)$') "
                f"THEN regexp_extract({raw_fmt}, '^(.+)[eE]([+-]?)([0-9]+)$', 1) || 'e' || "
                f"CASE WHEN regexp_extract({raw_fmt}, '^(.+)[eE]([+-]?)([0-9]+)$', 2) = '-' "
                f"THEN '-' ELSE '+' END || "
                f"lpad(CAST(CAST(regexp_extract({raw_fmt}, '^(.+)[eE]([+-]?)([0-9]+)$', 3) AS INT) AS VARCHAR), 2, '0') "
                f"ELSE {raw_fmt} END"
            )
            return (
                (f"CASE WHEN {col_sql} IS NULL THEN NULL "
                f"WHEN {col_sql} = 0.0 THEN '0' "
                f"ELSE {exp_norm} END"),
                [],
            )

    raise PipelineExecutionError(f"Unsupported cast {source_type} -> {target_type}.")


def _build_filter_predicate(
    col_name: str,
    col_type: LogicalType,
    spec: StrictFilterSpec,
) -> tuple[str, list]:
    col_sql = quote_identifier(col_name)
    op = spec.operator
    value = spec.value

    if op == "contains":
        assert isinstance(value, str)
        return f"COALESCE(contains(lower({col_sql}), lower(?)), FALSE)", [value]

    def _param(item):
        if col_type == "date":
            return parse_iso_date_literal(item)
        if col_type == "timestamp":
            return parse_iso_timestamp_literal(item)
        if col_type in {"int", "float"}:
            return float(item)
        return item

    lhs = f"CAST({col_sql} AS DOUBLE)" if col_type == "int" else col_sql

    if op == "in":
        assert isinstance(value, list)
        params = [_param(item) for item in value]
        placeholders = ", ".join("?" for _ in params)
        return f"COALESCE({lhs} IN ({placeholders}), FALSE)", params

    sql_op = {
        "eq": "=",
        "ne": "!=",
        "gt": ">",
        "gte": ">=",
        "lt": "<",
        "lte": "<=",
    }[op]
    return f"COALESCE({lhs} {sql_op} ?, FALSE)", [_param(value)]


def execute_steps_duckdb(
    conn: duckdb.DuckDBPyConnection,
    source_table_ref: str,
    initial_schema: Mapping[str, LogicalType],
    steps: Sequence[PipelineStep],
    staging_table_ref: str,
    *,
    allow_empty: bool = False,
    deadline: float | None = None,
) -> tuple[dict[str, LogicalType], ValidationReport]:
    """Execute validated PipelineSteps via parameterized DuckDB SQL (ELT runner).

    Writes only into `staging_table_ref` and drops it on any failure so no
    partial output survives.
    """
    validate_pipeline_steps(initial_schema, steps)

    quoted_source = quote_table_ref(source_table_ref)
    quoted_final_staging = quote_table_ref(staging_table_ref)
    temp_prefix = "_etl_step_"
    created_temps: list[str] = []

    def _make_temp_name(idx: int) -> str:
        name = f"{temp_prefix}{idx}"
        created_temps.append(name)
        return name

    schema: dict[str, LogicalType] = dict(initial_schema)
    current_ref = quoted_source
    step_reports: list[StepValidationReport] = []

    try:
        rows_initial = _count_rows_duckdb(conn, current_ref)
        nulls_before = _count_nulls_duckdb(conn, current_ref, list(schema.keys()))

        for index, step in enumerate(steps):
            if deadline is not None and time.monotonic() > deadline:
                raise PipelineTimeoutError("Pipeline execution timed out.")

            step_rows_in = _count_rows_duckdb(conn, current_ref)
            next_temp = quote_identifier(_make_temp_name(index))
            nulls_filled = 0
            duplicates_removed = 0
            cast_errors = 0
            warnings: list[str] = []

            if isinstance(step, TrimStringsStep):
                target_set = set(step.columns)
                selects = [quote_identifier(RESERVED_ROW_ID_COLUMN)]
                params: list = []
                for col in schema:
                    c_sql = quote_identifier(col)
                    if col in target_set:
                        expr, p = _trim_expr(c_sql, step.case)
                        selects.append(f"{expr} AS {c_sql}")
                        params.extend(p)
                    else:
                        selects.append(c_sql)
                conn.execute(
                    f"CREATE OR REPLACE TEMP TABLE {next_temp} AS "
                    f"SELECT {', '.join(selects)} FROM {current_ref} "
                    f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC",
                    params,
                )

            elif isinstance(step, DropNullsStep):
                joiner = " AND " if step.how == "any" else " OR "
                cond = joiner.join(
                    f"{quote_identifier(c)} IS NOT NULL" for c in step.columns
                )
                conn.execute(
                    f"CREATE OR REPLACE TEMP TABLE {next_temp} AS "
                    f"SELECT * FROM {current_ref} WHERE ({cond}) "
                    f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC"
                )

            elif isinstance(step, FillNullsStep):
                col_type = schema[step.column]
                c_sql = quote_identifier(step.column)
                null_row = conn.execute(
                    f"SELECT COUNT(*) FROM {current_ref} WHERE {c_sql} IS NULL"
                ).fetchone()
                nulls_filled = int(null_row[0]) if null_row else 0

                fill_param = (
                    float(step.value) if col_type == "float" else step.value
                )
                if col_type == "int" and not (INT64_MIN <= int(step.value) <= INT64_MAX):
                    raise PipelineExecutionError("Fill constant outside INT64 range.")

                selects = [quote_identifier(RESERVED_ROW_ID_COLUMN)]
                params = []
                for col in schema:
                    col_q = quote_identifier(col)
                    if col == step.column:
                        cast_suffix = (
                            "::DOUBLE"
                            if col_type == "float"
                            else "::BIGINT"
                            if col_type == "int"
                            else ""
                        )
                        selects.append(f"COALESCE({col_q}, ?{cast_suffix}) AS {col_q}")
                        params.append(fill_param)
                    else:
                        selects.append(col_q)
                conn.execute(
                    f"CREATE OR REPLACE TEMP TABLE {next_temp} AS "
                    f"SELECT {', '.join(selects)} FROM {current_ref} "
                    f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC",
                    params,
                )

            elif isinstance(step, DeduplicateStep):
                subset = list(schema.keys()) if step.subset is None else step.subset
                part_sql = ", ".join(quote_identifier(c) for c in subset)
                order_dir = "ASC" if step.keep == "first" else "DESC"
                rid_q = quote_identifier(RESERVED_ROW_ID_COLUMN)
                conn.execute(
                    f"CREATE OR REPLACE TEMP TABLE {next_temp} AS "
                    f"SELECT * FROM {current_ref} "
                    f"QUALIFY row_number() OVER (PARTITION BY {part_sql} ORDER BY {rid_q} {order_dir}) = 1 "
                    f"ORDER BY {rid_q} ASC"
                )
                duplicates_removed = step_rows_in - _count_rows_duckdb(conn, next_temp)

            elif isinstance(step, CastTypeStep):
                src_type = schema[step.column]
                c_sql = quote_identifier(step.column)
                cast_sql, cast_params = _cast_expr_sql(c_sql, src_type, step.target_type)
                selects = [quote_identifier(RESERVED_ROW_ID_COLUMN)]
                params = []
                for col in schema:
                    col_q = quote_identifier(col)
                    if col == step.column:
                        selects.append(f"{cast_sql} AS {col_q}")
                        params.extend(cast_params)
                    else:
                        selects.append(col_q)
                conn.execute(
                    f"CREATE OR REPLACE TEMP TABLE {next_temp} AS "
                    f"SELECT {', '.join(selects)} FROM {current_ref} "
                    f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC",
                    params,
                )
                # Count non-NULL inputs that became NULL after casting.
                before_nulls = _count_nulls_duckdb(conn, current_ref, [step.column])
                after_nulls = _count_nulls_duckdb(conn, next_temp, [step.column])
                cast_errors = max(0, after_nulls - before_nulls)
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
                schema[step.column] = step.target_type

            elif isinstance(step, RenameColumnsStep):
                selects = [quote_identifier(RESERVED_ROW_ID_COLUMN)]
                new_schema: dict[str, LogicalType] = {}
                for col, dtype in schema.items():
                    target_name = step.mapping.get(col, col)
                    selects.append(
                        f"{quote_identifier(col)} AS {quote_identifier(target_name)}"
                    )
                    new_schema[target_name] = dtype
                conn.execute(
                    f"CREATE OR REPLACE TEMP TABLE {next_temp} AS "
                    f"SELECT {', '.join(selects)} FROM {current_ref} "
                    f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC"
                )
                schema = new_schema

            elif isinstance(step, DropColumnsStep):
                drop_set = set(step.columns)
                keep_cols = [c for c in schema if c not in drop_set]
                selects = [
                    quote_identifier(RESERVED_ROW_ID_COLUMN),
                    *(quote_identifier(c) for c in keep_cols),
                ]
                conn.execute(
                    f"CREATE OR REPLACE TEMP TABLE {next_temp} AS "
                    f"SELECT {', '.join(selects)} FROM {current_ref} "
                    f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC"
                )
                schema = {c: schema[c] for c in keep_cols}

            elif isinstance(step, FilterRowsStep):
                col_type = schema[step.filter.column]
                predicate, params = _build_filter_predicate(
                    step.filter.column,
                    col_type,
                    step.filter,
                )
                conn.execute(
                    f"CREATE OR REPLACE TEMP TABLE {next_temp} AS "
                    f"SELECT * FROM {current_ref} WHERE ({predicate}) "
                    f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC",
                    params,
                )

            else:
                raise PipelineExecutionError(f"Step {index}: unsupported step type.")

            current_ref = next_temp
            step_rows_out = _count_rows_duckdb(conn, current_ref)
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

        rows_out = _count_rows_duckdb(conn, current_ref)
        if rows_out == 0 and not allow_empty:
            raise PipelineExecutionError("Pipeline produced 0 rows.")

        conn.execute(
            f"CREATE OR REPLACE TABLE {quoted_final_staging} AS "
            f"SELECT * FROM {current_ref} "
            f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC"
        )
        nulls_after = _count_nulls_duckdb(conn, quoted_final_staging, list(schema.keys()))

        report = build_validation_report(
            rows_in=rows_initial,
            rows_out=rows_out,
            nulls_before=nulls_before,
            nulls_after=nulls_after,
            step_reports=step_reports,
        )
        return schema, report

    except Exception:
        conn.execute(f"DROP TABLE IF EXISTS {quoted_final_staging}")
        raise
    finally:
        for temp_name in created_temps:
            conn.execute(f"DROP TABLE IF EXISTS {quote_identifier(temp_name)}")
