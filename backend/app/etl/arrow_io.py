from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd
import pyarrow as pa

from app.etl.constants import RESERVED_ROW_ID_COLUMN
from app.etl.schemas import LogicalType
from app.etl.sql_safety import quote_identifier, quote_table_ref

if TYPE_CHECKING:
    import duckdb


def arrow_type_to_logical(arrow_type: pa.DataType) -> LogicalType:
    if pa.types.is_int64(arrow_type) or pa.types.is_integer(arrow_type):
        return "int"
    if pa.types.is_floating(arrow_type):
        return "float"
    if pa.types.is_boolean(arrow_type):
        return "bool"
    if pa.types.is_date(arrow_type):
        return "date"
    if pa.types.is_timestamp(arrow_type):
        return "timestamp"
    if pa.types.is_string(arrow_type) or pa.types.is_large_string(arrow_type):
        return "string"
    raise TypeError(f"Unsupported Arrow column type: {arrow_type}")


def _pandas_types_mapper(arrow_type: pa.DataType):
    if pa.types.is_int64(arrow_type) or pa.types.is_integer(arrow_type):
        return pd.Int64Dtype()
    if pa.types.is_boolean(arrow_type):
        return pd.BooleanDtype()
    if pa.types.is_string(arrow_type) or pa.types.is_large_string(arrow_type):
        return pd.StringDtype()
    return None


def arrow_table_to_pandas(
    table: pa.Table,
    *,
    include_row_id: bool = True,
) -> tuple[pd.DataFrame, dict[str, LogicalType]]:
    """Convert an Arrow table to Pandas using strict nullable dtypes.

    - int64 -> pd.Int64Dtype() (never float64 on NULL)
    - bool -> pd.BooleanDtype()
    - string/large_string -> pd.StringDtype()
    - float64 -> float64
    - date32[day] -> Python datetime.date objects (None for NULL)
    - timestamp[us] -> datetime64[us] (UTC-naive)
    """
    schema: dict[str, LogicalType] = {}
    selected_names: list[str] = []

    for field in table.schema:
        if field.name == RESERVED_ROW_ID_COLUMN:
            if include_row_id:
                selected_names.append(field.name)
            continue
        selected_names.append(field.name)
        schema[field.name] = arrow_type_to_logical(field.type)

    if selected_names != list(table.column_names):
        table = table.select(selected_names)

    df = table.to_pandas(
        date_as_object=True,
        types_mapper=_pandas_types_mapper,
    )

    # Normalize timestamp columns to UTC-naive microsecond precision.
    for col_name, logical in schema.items():
        if logical == "timestamp":
            df[col_name] = df[col_name].astype("datetime64[us]")
        elif logical == "date":
            df[col_name] = pd.Series(
                [
                    val if isinstance(val, date) and not isinstance(val, datetime) else (
                        val.date() if isinstance(val, datetime) else None
                    )
                    for val in df[col_name].tolist()
                ],
                index=df.index,
                dtype=object,
            )

    return df, schema


def duckdb_table_to_pandas(
    conn: duckdb.DuckDBPyConnection,
    table_ref: str,
    columns: Sequence[str] | None = None,
    *,
    include_row_id: bool = True,
) -> tuple[pd.DataFrame, dict[str, LogicalType]]:
    """Read a DuckDB table ordered strictly by _row_id via to_arrow_table()."""
    quoted_table = quote_table_ref(table_ref)

    if columns is None:
        select_expr = "*"
    else:
        select_cols: list[str] = []
        if include_row_id:
            select_cols.append(quote_identifier(RESERVED_ROW_ID_COLUMN))
        select_cols.extend(quote_identifier(col) for col in columns)
        select_expr = ", ".join(select_cols)

    query = (
        f"SELECT {select_expr} FROM {quoted_table} "
        f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC"
    )
    arrow_table = conn.sql(query).to_arrow_table()
    return arrow_table_to_pandas(arrow_table, include_row_id=include_row_id)


def pandas_to_arrow_table(
    df: pd.DataFrame,
    schema: Mapping[str, LogicalType],
    *,
    include_row_id: bool = True,
) -> pa.Table:
    """Explicitly build an Arrow Table with valid null bitmaps for DuckDB load.

    Guarantees float64 NaN values become Arrow nulls (and therefore SQL NULL)
    rather than IEEE NaN, and Pandas missing values never become literal strings.
    """
    arrays: list[pa.Array] = []
    fields: list[pa.Field] = []

    if include_row_id:
        if RESERVED_ROW_ID_COLUMN not in df.columns:
            raise ValueError("Missing required internal '_row_id' column.")
        row_ids = df[RESERVED_ROW_ID_COLUMN].to_numpy(dtype="int64", na_value=-1)
        if np.any(pd.isna(df[RESERVED_ROW_ID_COLUMN].to_numpy())):
            raise ValueError("Internal '_row_id' column cannot contain NULL.")
        arrays.append(pa.array(row_ids, type=pa.int64()))
        fields.append(pa.field(RESERVED_ROW_ID_COLUMN, pa.int64(), nullable=False))

    for col_name, logical in schema.items():
        series = df[col_name]
        is_missing = pd.isna(series).to_numpy(dtype=bool)

        if logical == "string":
            values = [
                None if missing else str(val)
                for missing, val in zip(is_missing, series.tolist(), strict=True)
            ]
            arrays.append(pa.array(values, type=pa.string()))
            fields.append(pa.field(col_name, pa.string(), nullable=True))

        elif logical == "int":
            values = [
                None if missing else int(val)
                for missing, val in zip(is_missing, series.tolist(), strict=True)
            ]
            arrays.append(pa.array(values, type=pa.int64()))
            fields.append(pa.field(col_name, pa.int64(), nullable=True))

        elif logical == "float":
            raw_vals = np.empty(len(series), dtype="float64")
            for idx, (missing, val) in enumerate(
                zip(is_missing, series.tolist(), strict=True)
            ):
                if missing:
                    raw_vals[idx] = 0.0
                else:
                    fval = float(val)
                    if np.isnan(fval):
                        is_missing[idx] = True
                        raw_vals[idx] = 0.0
                    else:
                        raw_vals[idx] = fval
            arrays.append(pa.array(raw_vals, type=pa.float64(), mask=is_missing))
            fields.append(pa.field(col_name, pa.float64(), nullable=True))

        elif logical == "bool":
            values = [
                None if missing else bool(val)
                for missing, val in zip(is_missing, series.tolist(), strict=True)
            ]
            arrays.append(pa.array(values, type=pa.bool_()))
            fields.append(pa.field(col_name, pa.bool_(), nullable=True))

        elif logical == "date":
            values = [
                None
                if missing
                else (val.date() if isinstance(val, datetime) else val)
                for missing, val in zip(is_missing, series.tolist(), strict=True)
            ]
            arrays.append(pa.array(values, type=pa.date32()))
            fields.append(pa.field(col_name, pa.date32(), nullable=True))

        elif logical == "timestamp":
            ts_series = pd.Series(series, index=df.index).astype("datetime64[us]")
            mask = pd.isna(ts_series).to_numpy(dtype=bool)
            values = [
                None if missing else val.to_pydatetime()
                for missing, val in zip(mask, ts_series.tolist(), strict=True)
            ]
            arrays.append(pa.array(values, type=pa.timestamp("us")))
            fields.append(pa.field(col_name, pa.timestamp("us"), nullable=True))

        else:
            raise TypeError(f"Unsupported logical column type: {logical}")

    return pa.Table.from_arrays(arrays, schema=pa.schema(fields))


def write_arrow_table_to_duckdb(
    conn: duckdb.DuckDBPyConnection,
    table: pa.Table,
    target_table_ref: str,
) -> None:
    """Persist an explicit Arrow table into DuckDB ordered by _row_id."""
    quoted_target = quote_table_ref(target_table_ref)
    view_name = "_etl_arrow_stage_view"
    conn.register(view_name, table)
    try:
        conn.execute(
            f"CREATE OR REPLACE TABLE {quoted_target} AS "
            f'SELECT * FROM "{view_name}" '
            f"ORDER BY {quote_identifier(RESERVED_ROW_ID_COLUMN)} ASC"
        )
    finally:
        conn.unregister(view_name)
